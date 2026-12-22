"""Background tasks."""

from __future__ import annotations

import contextlib
import logging
import uuid
from datetime import UTC, datetime
from functools import cache

import anthropic
import procrastinate
import sqlalchemy.exc
from procrastinate.exceptions import AlreadyEnqueued

from brainos.agent import usage_meter
from brainos.config import get_settings
from brainos.db.enums import BriefKind
from brainos.db.models import Note
from brainos.db.session import Database
from brainos.ingest.vault import organise_one, process_one
from brainos.integrations.tool_source import build_tool_source
from brainos.jobs.app import AGENTS_QUEUE, INGEST_QUEUE, queue
from brainos.memory.write import WriteDeps, build_write_deps, reindex_note
from brainos.proactive.runner import pending_runs, run_brief
from brainos.proactive.schedule import DueRun
from brainos.tools.mcp_registry import ToolSource

log = logging.getLogger(__name__)


@cache
def _db() -> Database:
    return Database.from_settings(get_settings())


@cache
def _deps() -> WriteDeps:
    return build_write_deps(get_settings())


@cache
def _tool_source() -> ToolSource:
    return build_tool_source(get_settings())


# Only transient failures are retried. Bad input (a blocked link, a non-PDF, a page with no
# text) raises ExtractionError/CaptureError and fails at once; the user can retry from the inbox.
TRANSIENT_ERRORS: list[type[Exception]] = [
    anthropic.APIConnectionError,  # includes timeouts
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    sqlalchemy.exc.OperationalError,
    OSError,
]


_RETRY = procrastinate.RetryStrategy(
    max_attempts=3, exponential_wait=5, retry_exceptions=TRANSIENT_ERRORS
)


@queue.task(name="process_item", queue=INGEST_QUEUE, retry=_RETRY)
async def process_item_task(item_id: str) -> None:
    """Run the write path for one inbox item. Failures are recorded on the item, then retried."""
    note_id = await process_one(_db().sessionmaker, uuid.UUID(item_id), _deps())
    if note_id is not None and _deps().organiser is not None:
        await organise_note_task.defer_async(note_id=str(note_id))


@queue.task(name="organise_note", queue=INGEST_QUEUE, retry=_RETRY)
async def organise_note_task(note_id: str) -> None:
    """Classify a note into PARA and update the knowledge graph from it."""
    await organise_one(_db().sessionmaker, uuid.UUID(note_id), _deps())


@queue.task(name="reindex_note", queue=INGEST_QUEUE, retry=_RETRY)
async def reindex_note_task(note_id: str) -> None:
    """After a user edit: rebuild chunks and links, then re-organise."""
    async with _db().sessionmaker() as session:
        note = await session.get(Note, uuid.UUID(note_id), with_for_update=True)
        if note is None:
            return
        with usage_meter.metering() as calls:
            await reindex_note(session, note, _deps())
        usage_meter.save(session, note.user_id, calls, label=f"Re-index edit: {note.title}")
        await session.commit()
    await organise_one(_db().sessionmaker, uuid.UUID(note_id), _deps())


# --- Proactive agents (Phase 5, ADR 0010) --------------------------------------------------------


@queue.periodic(cron="*/5 * * * *", periodic_id="proactive_tick")
@queue.task(name="proactive_tick", queue=AGENTS_QUEUE, queueing_lock="proactive_tick")
async def proactive_tick_task(timestamp: int) -> None:
    """Every 5 minutes: queue the briefs that are due (catching up on missed ones within each
    job's grace window). The commitment check needs no model, so it runs right here."""
    settings = get_settings()
    if not settings.scheduled_jobs_enabled:
        return
    now = datetime.now(UTC)
    async with _db().sessionmaker() as session:
        pending = await pending_runs(session, settings, now)
    for user_id, run in pending:
        if run.kind is BriefKind.COMMITMENT_ALERT:
            await run_brief(
                _db().sessionmaker, settings, _tool_source(), user_id=user_id, run=run, now=now
            )
            continue
        with contextlib.suppress(AlreadyEnqueued):
            await generate_brief_task.configure(
                queueing_lock=f"brief:{user_id}:{run.kind.value}:{run.period}"
            ).defer_async(
                user_id=str(user_id),
                kind=run.kind.value,
                period=run.period,
                scheduled_for=run.scheduled_for.isoformat(),
            )


@queue.task(name="generate_brief", queue=AGENTS_QUEUE, retry=_RETRY)
async def generate_brief_task(
    user_id: str, kind: str, period: str, scheduled_for: str, force: bool = False
) -> None:
    run = DueRun(BriefKind(kind), datetime.fromisoformat(scheduled_for), period)
    brief = await run_brief(
        _db().sessionmaker,
        get_settings(),
        _tool_source(),
        user_id=uuid.UUID(user_id),
        run=run,
        now=datetime.now(UTC),
        force=force,
    )
    if brief is not None:
        log.info("%s for %s: %s", kind, period, brief.status.value)


async def enqueue_brief(user_id: uuid.UUID, run: DueRun) -> None:
    """ "Generate now" from the web app: remake today's brief of this kind."""
    await generate_brief_task.defer_async(
        user_id=str(user_id),
        kind=run.kind.value,
        period=run.period,
        scheduled_for=run.scheduled_for.isoformat(),
        force=True,
    )


async def enqueue_process_item(item_id: uuid.UUID) -> None:
    await process_item_task.defer_async(item_id=str(item_id))


async def enqueue_reindex_note(note_id: uuid.UUID) -> None:
    await reindex_note_task.defer_async(note_id=str(note_id))


async def enqueue_organise_note(note_id: uuid.UUID) -> None:
    await organise_note_task.defer_async(note_id=str(note_id))
