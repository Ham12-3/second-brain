"""Generate briefs (ADR 0010).

Facts are gathered in code (cheap, exact, testable) and handed to a read-only writer agent as
plain text plus citable `search_result` blocks, so every claim can link to its note. The
writer has only `read` tools: content in notes or calendar events can't make it change
anything, whatever it says. The commitment alert needs no model at all.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.agent.orchestrator import Orchestrator
from brainos.config import Settings
from brainos.db.enums import (
    ApprovalStatus,
    BriefKind,
    BriefStatus,
    Channel,
    CommitmentStatus,
    EntityType,
    ItemStatus,
    ParaBucket,
    TaskStatus,
)
from brainos.db.models import Approval, Brief, Commitment, Entity, Item, Note, Task
from brainos.proactive.commitments import (
    Reminder,
    alert_content,
    describe,
    due_reminders,
    local_day,
    mark_told,
)
from brainos.proactive.schedule import DueRun
from brainos.tools.graph_tools import _grouped_results, _note_titles
from brainos.tools.memory_tools import note_source

log = logging.getLogger(__name__)

WriterFactory = Callable[[BriefKind], Awaitable[Orchestrator]]

MAX_NOTE_RESULTS = 25
SUMMARY_CHARS = 400
RETRY_FAILED_AFTER = timedelta(minutes=30)
STALE_TASK_DAYS = 14


@dataclass
class Gathered:
    text: str
    blocks: list[dict[str, Any]] = field(default_factory=list)
    reminders: list[Reminder] = field(default_factory=list)


def title_for(kind: BriefKind, run: DueRun) -> str:
    day = f"{run.scheduled_for:%a %d %b}"
    return {
        BriefKind.MORNING_BRIEF: f"Morning brief · {day}",
        BriefKind.WEEKLY_REVIEW: f"Weekly review · week to {day}",
        BriefKind.COMMITMENT_ALERT: f"Promises to keep an eye on · {day}",
    }[kind]


def _note_block(note: Note) -> dict[str, Any]:
    text = (note.summary or note.body or "").strip()[:SUMMARY_CHARS] or "(empty note)"
    when = note.occurred_at or note.created_at
    para = note.para_bucket.value if note.para_bucket else "unsorted"
    return {
        "type": "search_result",
        "source": note_source(note.id),
        "title": f"{note.title} ({when:%Y-%m-%d}, {para})",
        "content": [{"type": "text", "text": text}],
        "citations": {"enabled": True},
    }


def _day(value: datetime, tz: str) -> str:
    return f"{value.astimezone(ZoneInfo(tz)):%a %d %b}"


async def _grouped(
    session: AsyncSession, lines: list[tuple[uuid.UUID | None, str]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Lines backed by a note become citable search results; the rest stay plain text."""
    by_note: OrderedDict[uuid.UUID | None, list[str]] = OrderedDict()
    loose = []
    for note_id, line in lines:
        if note_id is None:
            loose.append(line)
        else:
            by_note.setdefault(note_id, []).append(line)
    notes = await _note_titles(session, {k for k in by_note if k is not None})
    loose += [line for nid, ls in by_note.items() if nid not in notes for line in ls]
    return _grouped_results(by_note, notes), loose


async def _open_tasks(session: AsyncSession, user_id: uuid.UUID) -> list[Task]:
    return list(
        await session.scalars(
            select(Task)
            .where(Task.user_id == user_id, Task.status.in_([TaskStatus.TODO, TaskStatus.DOING]))
            .order_by(Task.due_at.nulls_last(), Task.created_at)
        )
    )


async def _needs_you(session: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[str]:
    approvals = await session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(Approval.user_id == user_id, Approval.status == ApprovalStatus.PENDING)
    )
    failed = await session.scalar(
        select(func.count())
        .select_from(Item)
        .where(Item.user_id == user_id, Item.status == ItemStatus.FAILED)
    )
    waiting = await session.scalar(
        select(func.count())
        .select_from(Item)
        .where(
            Item.user_id == user_id,
            Item.status == ItemStatus.INBOX,
            Item.created_at < now - timedelta(days=1),
        )
    )
    out = []
    if approvals:
        out.append(f"{approvals} action(s) waiting for your approval")
    if failed:
        out.append(f"{failed} capture(s) failed to process (retry from the Inbox)")
    if waiting:
        out.append(f"{waiting} capture(s) waiting in the Inbox for over a day")
    return out


def _section(label: str, lines: list[str]) -> str:
    return f"{label}\n" + "\n".join(f"- {line}" for line in lines) if lines else ""


async def gather_morning(
    session: AsyncSession,
    user_id: uuid.UUID,
    settings: Settings,
    now: datetime,
    *,
    has_calendar: bool,
) -> Gathered:
    tz = settings.timezone
    today = local_day(now, tz)
    reminders = await due_reminders(
        session,
        user_id,
        now=now,
        tz=tz,
        soon_days=settings.commitment_due_soon_days,
        only_new=False,
    )
    promise_lines = [
        (
            r.commitment.source_note_id,
            f"{r.state.value.replace('_', ' ').upper()}: {describe(r.commitment, tz)}",
        )
        for r in sorted(reminders, key=lambda r: r.state.value != "overdue")
    ]
    task_lines = []
    for t in await _open_tasks(session, user_id):
        if t.due_at is None:
            continue
        due = local_day(t.due_at, tz)
        if due < today:
            task_lines.append(
                (t.note_id, f"OVERDUE task: {t.title} (was due {_day(t.due_at, tz)})")
            )
        elif due == today:
            task_lines.append((t.note_id, f"Task due today: {t.title}"))
        elif due <= today + timedelta(days=settings.commitment_due_soon_days):
            task_lines.append((t.note_id, f"Task due {_day(t.due_at, tz)}: {t.title}"))
    blocks, loose = await _grouped(session, promise_lines + task_lines)

    last = await session.scalar(
        select(func.max(Brief.created_at)).where(
            Brief.user_id == user_id,
            Brief.kind == BriefKind.MORNING_BRIEF,
            Brief.status == BriefStatus.READY,
        )
    )
    since = max(last or now - timedelta(days=1), now - timedelta(days=4))
    new_notes = list(
        await session.scalars(
            select(Note)
            .where(Note.user_id == user_id, Note.deleted_at.is_(None), Note.created_at > since)
            .order_by(Note.created_at.desc())
            .limit(MAX_NOTE_RESULTS)
        )
    )
    blocks += [_note_block(n) for n in new_notes]

    parts = [
        f"Write my morning brief for {today:%A %d %B %Y}.",
        "Calendar: connected. Use the calendar tools to get today's events."
        if has_calendar
        else "Calendar: not connected.",
        _section("Promises and tasks with no source note:", loose),
        f"Promises and tasks from my notes: {len(promise_lines) + len(task_lines)} "
        "(in the search results below)."
        if promise_lines or task_lines
        else "No promises or tasks are due.",
        f"Notes saved since {_day(since, tz)}: {len(new_notes)} (in the search results below, "
        "after the promises and tasks)."
        if new_notes
        else f"No notes saved since {_day(since, tz)}.",
        _section("Needs me:", await _needs_you(session, user_id, now)),
    ]
    return Gathered("\n\n".join(p for p in parts if p), blocks, reminders)


async def _quiet_projects(
    session: AsyncSession, user_id: uuid.UUID, now: datetime, quiet_days: int
) -> list[str]:
    projects = await session.scalars(
        select(Entity).where(
            Entity.user_id == user_id,
            Entity.type == EntityType.PROJECT,
            Entity.deleted_at.is_(None),
        )
    )
    lines = []
    for e in projects:
        # Activity = notes filed under the project, and work on its tasks. Mere mentions don't
        # count: a person's profile naming the project says nothing about the project.
        last_note = await session.scalar(
            select(func.max(func.coalesce(Note.occurred_at, Note.created_at))).where(
                Note.user_id == user_id, Note.deleted_at.is_(None), Note.para_entity_id == e.id
            )
        )
        last_task = await session.scalar(
            select(func.max(Task.updated_at)).where(Task.project_entity_id == e.id)
        )
        last = max((d for d in (last_note, last_task) if d is not None), default=None)
        if last is None or last > now - timedelta(days=quiet_days):
            continue
        filed = await session.scalar(
            select(func.count())
            .select_from(Note)
            .where(
                Note.para_entity_id == e.id,
                Note.para_bucket == ParaBucket.PROJECT,
                Note.deleted_at.is_(None),
            )
        )
        open_tasks = await session.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.project_entity_id == e.id,
                Task.status.in_([TaskStatus.TODO, TaskStatus.DOING]),
            )
        )
        if not filed and not open_tasks:
            continue  # nothing still treats it as active
        lines.append(
            f"{e.name}: last activity {last:%d %b %Y}; {filed} note(s) still filed under "
            f"Projects; {open_tasks} open task(s)"
        )
    return lines


async def gather_weekly(
    session: AsyncSession, user_id: uuid.UUID, settings: Settings, now: datetime
) -> Gathered:
    tz = settings.timezone
    start = now - timedelta(days=7)
    captured = list(
        await session.scalars(
            select(Note)
            .where(Note.user_id == user_id, Note.deleted_at.is_(None), Note.created_at > start)
            .order_by(Note.created_at.desc())
        )
    )
    buckets = Counter(n.para_bucket.value if n.para_bucket else "unsorted" for n in captured)
    by_bucket = ", ".join(f"{k} {v}" for k, v in sorted(buckets.items())) or "none"

    done_tasks = await session.scalars(
        select(Task).where(
            Task.user_id == user_id, Task.status == TaskStatus.DONE, Task.completed_at > start
        )
    )
    kept = await session.scalars(
        select(Commitment).where(
            Commitment.user_id == user_id,
            Commitment.status == CommitmentStatus.DONE,
            Commitment.completed_at > start,
        )
    )
    done_lines = [f"Done: {t.title}" for t in done_tasks] + [
        f"Kept: {describe(c, tz)}" for c in kept
    ]

    stuck: list[tuple[uuid.UUID | None, str]] = [
        (
            r.commitment.source_note_id,
            f"{r.state.value.replace('_', ' ').upper()}: {describe(r.commitment, tz)}",
        )
        for r in await due_reminders(session, user_id, now=now, tz=tz, soon_days=0, only_new=False)
        if r.state.value == "overdue"
    ]
    today = local_day(now, tz)
    for t in await _open_tasks(session, user_id):
        if t.due_at is not None and local_day(t.due_at, tz) < today:
            stuck.append((t.note_id, f"OVERDUE task: {t.title} (due {_day(t.due_at, tz)})"))
        elif t.due_at is None and t.created_at < now - timedelta(days=STALE_TASK_DAYS):
            stuck.append(
                (t.note_id, f"Open {(now - t.created_at).days} days, no due date: {t.title}")
            )
    blocks, loose = await _grouped(session, stuck)
    blocks += [_note_block(n) for n in captured[:MAX_NOTE_RESULTS]]

    quiet = await _quiet_projects(session, user_id, now, settings.quiet_project_days)
    parts = [
        f"Write my weekly review for the 7 days to {today:%A %d %B %Y}.",
        f"Captured this week: {len(captured)} note(s) ({by_bucket})"
        + (
            f"; the newest {min(len(captured), MAX_NOTE_RESULTS)} are in the search results "
            "below, after anything stuck."
            if captured
            else "."
        ),
        _section("Finished this week:", done_lines) or "Nothing marked done this week.",
        f"Stuck (overdue or open a long time): {len(stuck)} (in the search results below)."
        if stuck
        else "Nothing overdue or stuck.",
        _section("Stuck, with no source note:", loose),
        _section("Needs me:", await _needs_you(session, user_id, now)),
        _section(
            f"Projects with no activity for {settings.quiet_project_days}+ days "
            "(candidates to archive):",
            quiet,
        )
        or "No quiet projects.",
    ]
    return Gathered("\n\n".join(p for p in parts if p), blocks)


async def _existing(
    session: AsyncSession, user_id: uuid.UUID, kind: BriefKind, period: str
) -> Brief | None:
    return await session.scalar(
        select(Brief).where(Brief.user_id == user_id, Brief.kind == kind, Brief.period == period)
    )


def should_generate(existing: Brief | None, now: datetime) -> bool:
    """For scheduled runs: once per period; a failed one is retried after a pause."""
    if existing is None:
        return True
    return existing.status is BriefStatus.FAILED and existing.updated_at < now - RETRY_FAILED_AFTER


async def _store(
    session: AsyncSession,
    existing: Brief | None,
    *,
    user_id: uuid.UUID,
    kind: BriefKind,
    run: DueRun,
    **fields: Any,
) -> Brief:
    brief = existing or Brief(user_id=user_id, kind=kind, period=run.period)
    brief.scheduled_for = run.scheduled_for
    brief.title = title_for(kind, run)
    brief.delivered_at = None
    brief.error = fields.pop("error_text", None)
    for key, value in fields.items():
        setattr(brief, key, value)
    session.add(brief)
    await session.commit()
    await session.refresh(brief)
    return brief


async def generate(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: BriefKind,
    run: DueRun,
    settings: Settings,
    writer: WriterFactory,
    now: datetime,
    force: bool = False,
) -> Brief | None:
    """Make (or remake, with `force`) the brief for `run`. None: nothing to say (alerts only)
    or already done."""
    existing = await _existing(session, user_id, kind, run.period)
    if not force and not should_generate(existing, now):
        return None

    if kind is BriefKind.COMMITMENT_ALERT:
        reminders = await due_reminders(
            session,
            user_id,
            now=now,
            tz=settings.timezone,
            soon_days=settings.commitment_due_soon_days,
            only_new=not force,
        )
        if not reminders:
            await session.commit()  # keeps any lowered reminder states
            return None
        text, segments, sources = await alert_content(session, reminders, settings.timezone)
        mark_told(reminders, now)
        return await _store(
            session,
            existing,
            user_id=user_id,
            kind=kind,
            run=run,
            status=BriefStatus.READY,
            body=text,
            segments=segments,
            sources=sources,
            cost_usd=Decimal(0),
        )

    orchestrator = await writer(kind)
    if kind is BriefKind.MORNING_BRIEF:
        external = await orchestrator.external_tools() if orchestrator.external_tools else []
        has_calendar = any(t.name.startswith("calendar__") for t in external)
        gathered = await gather_morning(session, user_id, settings, now, has_calendar=has_calendar)
    else:
        gathered = await gather_weekly(session, user_id, settings, now)

    done: dict[str, Any] | None = None
    error = "the writer stopped without an answer"
    async for event in orchestrator.run(
        session,
        user_id=user_id,
        question=gathered.text,
        channel=Channel.JOB,
        now=now,
        title=title_for(kind, run),
        context=gathered.blocks,
    ):
        if event.type == "done":
            done = event.data
        elif event.type == "error":
            error = str(event.data.get("message", error))

    if done is None:
        log.warning("%s for %s failed: %s", kind.value, run.period, error)
        return await _store(
            session,
            existing,
            user_id=user_id,
            kind=kind,
            run=run,
            status=BriefStatus.FAILED,
            body="",
            segments=[],
            sources=[],
            cost_usd=Decimal(0),
            error_text=error,
        )
    if gathered.reminders:
        mark_told(gathered.reminders, now)
    return await _store(
        session,
        existing,
        user_id=user_id,
        kind=kind,
        run=run,
        status=BriefStatus.READY,
        body=done["answer"],
        segments=done["segments"],
        sources=done["sources"],
        cost_usd=Decimal(done.get("cost_usd") or 0),
        run_id=uuid.UUID(done["run_id"]),
        conversation_id=uuid.UUID(done["conversation_id"]),
    )
