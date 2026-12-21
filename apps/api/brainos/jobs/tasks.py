"""Background tasks."""

from __future__ import annotations

import uuid
from functools import cache

import anthropic
import procrastinate
import sqlalchemy.exc

from brainos.config import get_settings
from brainos.db.models import Note
from brainos.db.session import Database
from brainos.ingest.vault import organise_one, process_one
from brainos.jobs.app import INGEST_QUEUE, queue
from brainos.memory.write import WriteDeps, build_write_deps, reindex_note


@cache
def _db() -> Database:
    return Database.from_settings(get_settings())


@cache
def _deps() -> WriteDeps:
    return build_write_deps(get_settings())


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
        await reindex_note(session, note, _deps())
        await session.commit()
    await organise_one(_db().sessionmaker, uuid.UUID(note_id), _deps())


async def enqueue_process_item(item_id: uuid.UUID) -> None:
    await process_item_task.defer_async(item_id=str(item_id))


async def enqueue_reindex_note(note_id: uuid.UUID) -> None:
    await reindex_note_task.defer_async(note_id=str(note_id))


async def enqueue_organise_note(note_id: uuid.UUID) -> None:
    await organise_note_task.defer_async(note_id=str(note_id))
