"""Organise one note: gather context, ask the organiser, apply the result to the graph."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from brainos.agent import usage_meter
from brainos.db.models import Note
from brainos.memory.graph import ApplyReport, apply_organised, known_entities_for, para_refs
from brainos.memory.organiser import ClaudeOrganiser, NoteInput, Organiser


async def organise_note(
    session: AsyncSession, note_id: uuid.UUID, organiser: Organiser
) -> ApplyReport | None:
    """Caller commits. Returns None if the note is gone or the model declined."""
    note = await session.get(Note, note_id, with_for_update=True)
    if note is None or note.deleted_at is not None:
        return None
    known = await known_entities_for(session, note.user_id, note.title, note.body)
    refs = await para_refs(session, note.user_id)
    when = (note.occurred_at or note.created_at).date()
    with usage_meter.metering() as calls:
        result = await organiser.organise(NoteInput(note.title, note.body, when, known, refs))
    usage_meter.save(session, note.user_id, calls, label=f"Organise: {note.title}")
    if result is None:
        return None
    version = organiser.prompt.id if isinstance(organiser, ClaudeOrganiser) else "custom"
    return await apply_organised(session, note, result, version)
