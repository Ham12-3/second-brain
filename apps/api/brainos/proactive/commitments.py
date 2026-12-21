"""The commitment tracker: tell the user once when a promise becomes due soon, and once when it
becomes overdue (ADR 0010). The state lives on the commitment, so the morning brief and the
daily check never repeat each other, and a promise moved to a later date starts over."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import CommitmentDirection, CommitmentStatus, ReminderState
from brainos.db.models import Commitment, Note

_RANK = {None: 0, ReminderState.DUE_SOON: 1, ReminderState.OVERDUE: 2}


def local_day(value: datetime, tz: str) -> date:
    return value.astimezone(ZoneInfo(tz)).date()


def state_of(c: Commitment, today: date, soon_days: int, tz: str) -> ReminderState | None:
    if c.due_at is None or c.status is not CommitmentStatus.OPEN:
        return None
    due = local_day(c.due_at, tz)
    if due < today:
        return ReminderState.OVERDUE
    if due <= today + timedelta(days=soon_days):
        return ReminderState.DUE_SOON
    return None


@dataclass(frozen=True)
class Reminder:
    commitment: Commitment
    state: ReminderState


async def open_with_due_dates(session: AsyncSession, user_id: uuid.UUID) -> list[Commitment]:
    rows = await session.scalars(
        select(Commitment)
        .where(
            Commitment.user_id == user_id,
            Commitment.status == CommitmentStatus.OPEN,
            Commitment.due_at.is_not(None),
        )
        .order_by(Commitment.due_at)
    )
    return list(rows)


async def due_reminders(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    now: datetime,
    tz: str,
    soon_days: int,
    only_new: bool = True,
) -> list[Reminder]:
    """Commitments due soon or overdue. With `only_new`, only escalations not yet told.

    Also lowers a stored state when the due date moved later (no reminder for that)."""
    today = local_day(now, tz)
    reminders = []
    for c in await open_with_due_dates(session, user_id):
        state = state_of(c, today, soon_days, tz)
        if _RANK[state] < _RANK[c.reminder_state]:
            c.reminder_state = state  # rescheduled: future escalations get told again
            continue
        if state is None:
            continue
        if not only_new or _RANK[state] > _RANK[c.reminder_state]:
            reminders.append(Reminder(c, state))
    return reminders


def mark_told(reminders: list[Reminder], now: datetime) -> None:
    for r in reminders:
        if _RANK[r.state] > _RANK[r.commitment.reminder_state]:
            r.commitment.reminder_state = r.state
            r.commitment.reminded_at = now


def describe(c: Commitment, tz: str) -> str:
    who = c.counterparty_name
    head = (
        f"You promised {who}" if c.direction is CommitmentDirection.I_OWE else f"{who} promised you"
    )
    due = f" (due {c.due_at.astimezone(ZoneInfo(tz)):%a %d %b})" if c.due_at else ""
    return f"{head}: {c.description}{due}"


async def alert_content(
    session: AsyncSession, reminders: list[Reminder], tz: str
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """(text, segments, sources) in the chat answer's shapes, citing each promise's note."""
    note_ids = {r.commitment.source_note_id for r in reminders if r.commitment.source_note_id}
    titles = {
        n.id: n.title for n in await session.scalars(select(Note).where(Note.id.in_(note_ids)))
    }
    numbers: dict[uuid.UUID, int] = {}
    sources: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    groups = [
        ("Overdue:", ReminderState.OVERDUE),
        ("Due soon:", ReminderState.DUE_SOON),
    ]
    first = True
    for label, state in groups:
        items = [r for r in reminders if r.state is state]
        if not items:
            continue
        segments.append({"text": ("" if first else "\n\n") + label, "sources": []})
        first = False
        for r in items:
            cited: list[int] = []
            nid = r.commitment.source_note_id
            if nid is not None and nid in titles:
                if nid not in numbers:
                    numbers[nid] = len(numbers) + 1
                    sources.append(
                        {
                            "n": numbers[nid],
                            "note_id": str(nid),
                            "title": titles[nid],
                            "cited_texts": [],
                        }
                    )
                cited = [numbers[nid]]
            segments.append({"text": "\n- " + describe(r.commitment, tz), "sources": cited})
    text = "".join(s["text"] for s in segments)
    return text, segments, sources
