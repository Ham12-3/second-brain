"""Agent tools over the knowledge graph: entities, commitments, tasks, and saving notes.

Read tools return `search_result` blocks grouped by the note each fact or promise came from
(source `note:<uuid>`), so answers built on them still cite notes.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import (
    CommitmentDirection,
    CommitmentStatus,
    RiskLevel,
    SourceKind,
    TaskStatus,
)
from brainos.db.models import Commitment, Entity, EntityLink, Fact, Note, NoteEntity, Task
from brainos.memory.graph import find_entity, parse_day
from brainos.memory.write import capture_text
from brainos.tools.base import Tool, ToolContext, ToolOutput
from brainos.tools.memory_tools import note_source


def _day(value: datetime | None) -> str:
    return f"{value:%a %d %b %Y}" if value else "no date"


async def _note_titles(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, Note]:
    if not ids:
        return {}
    return {n.id: n for n in await session.scalars(select(Note).where(Note.id.in_(ids)))}


def _grouped_results(
    lines_by_note: OrderedDict[uuid.UUID | None, list[str]], notes: dict[uuid.UUID, Note]
) -> list[dict[str, Any]]:
    results = []
    for note_id, lines in lines_by_note.items():
        if note_id is None or note_id not in notes:
            continue
        note = notes[note_id]
        results.append(
            {
                "type": "search_result",
                "source": note_source(note_id),
                "title": f"{note.title} ({_day(note.occurred_at or note.updated_at)})",
                "content": [{"type": "text", "text": line} for line in lines],
                "citations": {"enabled": True},
            }
        )
    return results


# --- get_entity ----------------------------------------------------------------------------------


async def _get_entity(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    entity = await find_entity(ctx.session, ctx.user_id, str(args.get("name", "")))
    if entity is None:
        return ToolOutput(
            "No person, project or other entity by that name. Try search_memory instead.",
            summary="not found",
        )
    session = ctx.session
    facts = (
        await session.scalars(
            select(Fact)
            .where(Fact.subject_entity_id == entity.id)
            .order_by(Fact.predicate, Fact.valid_from)
        )
    ).all()
    by_note: OrderedDict[uuid.UUID | None, list[str]] = OrderedDict()
    for f in facts:
        if f.is_current:
            when = f" (current, since {_day(f.valid_from)})" if f.valid_from else " (current)"
        else:
            when = (
                f" (no longer true; replaced {_day(f.valid_to)})" if f.valid_to else " (superseded)"
            )
        by_note.setdefault(f.source_note_id, []).append(
            f"{entity.name}: {f.predicate} = {f.object_text}{when}"
        )

    now = datetime.now(UTC)
    commitments = (
        await session.scalars(
            select(Commitment).where(
                Commitment.counterparty_entity_id == entity.id,
                Commitment.status == CommitmentStatus.OPEN,
            )
        )
    ).all()
    for c in commitments:
        by_note.setdefault(c.source_note_id, []).append(_commitment_line(c, now))

    links_out = (
        await session.execute(
            select(EntityLink.relation, Entity.name, EntityLink.source_note_id)
            .join(Entity, Entity.id == EntityLink.to_entity_id)
            .where(EntityLink.from_entity_id == entity.id)
        )
    ).all()
    links_in = (
        await session.execute(
            select(EntityLink.relation, Entity.name, EntityLink.source_note_id)
            .join(Entity, Entity.id == EntityLink.from_entity_id)
            .where(EntityLink.to_entity_id == entity.id)
        )
    ).all()
    for relation, other, note_id in links_out:
        by_note.setdefault(note_id, []).append(
            f"{entity.name} {relation.replace('_', ' ')} {other}"
        )
    for relation, other, note_id in links_in:
        by_note.setdefault(note_id, []).append(
            f"{other} {relation.replace('_', ' ')} {entity.name}"
        )

    note_rows = (
        await session.scalars(
            select(Note)
            .join(NoteEntity, NoteEntity.note_id == Note.id)
            .where(NoteEntity.entity_id == entity.id, Note.deleted_at.is_(None))
            .order_by(Note.occurred_at.desc().nulls_last())
            .limit(15)
        )
    ).all()
    for n in note_rows:
        by_note.setdefault(n.id, []).append(
            f"Note about {entity.name}: {n.title}" + (f". {n.summary}" if n.summary else "")
        )

    notes = await _note_titles(session, {k for k in by_note if k is not None})
    profile = [
        f"{entity.name} ({entity.type.value})"
        + (f": {entity.description}" if entity.description else ""),
    ]
    if entity.aliases:
        profile.append("Also called: " + ", ".join(entity.aliases))
    profile.append(
        "Use get_note with a note id for full detail; search_memory for anything not listed."
    )
    results = [
        {
            "type": "search_result",
            "source": f"entity:{entity.id}",
            "title": f"{entity.name} (profile)",
            "content": [{"type": "text", "text": line} for line in profile],
            "citations": {"enabled": True},
        },
        *_grouped_results(by_note, notes),
    ]
    return ToolOutput(
        results, summary=f"entity {entity.name}: {len(facts)} facts, {len(notes)} notes"
    )


# --- commitments and tasks ---------------------------------------------------------------------


def _commitment_line(c: Commitment, now: datetime) -> str:
    who = c.counterparty_name
    head = (
        f"You promised {who}" if c.direction is CommitmentDirection.I_OWE else f"{who} promised you"
    )
    due = f", due {_day(c.due_at)}" if c.due_at else ""
    overdue = (
        " (OVERDUE)" if c.status is CommitmentStatus.OPEN and c.due_at and c.due_at < now else ""
    )
    state = "" if c.status is CommitmentStatus.OPEN else f" [{c.status.value}]"
    return f"{head}: {c.description}{due}{overdue}{state}"


async def _list_commitments(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = select(Commitment).where(Commitment.user_id == ctx.user_id)
    if args.get("status", "open") == "open":
        query = query.where(Commitment.status == CommitmentStatus.OPEN)
    direction = args.get("direction", "any")
    if direction in ("i_owe", "owed_to_me"):
        query = query.where(Commitment.direction == CommitmentDirection(direction))
    rows = (await ctx.session.scalars(query.order_by(Commitment.due_at.nulls_last()))).all()
    if not rows:
        return ToolOutput("No matching commitments in your notes.", summary="0 commitments")
    now = datetime.now(UTC)
    by_note: OrderedDict[uuid.UUID | None, list[str]] = OrderedDict()
    for c in rows:
        by_note.setdefault(c.source_note_id, []).append(_commitment_line(c, now))
    notes = await _note_titles(ctx.session, {k for k in by_note if k is not None})
    results = _grouped_results(by_note, notes)
    return ToolOutput(
        results or "No matching commitments in your notes.", summary=f"{len(rows)} commitments"
    )


async def _list_tasks(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = select(Task).where(
        Task.user_id == ctx.user_id, Task.status.in_([TaskStatus.TODO, TaskStatus.DOING])
    )
    project = str(args.get("project", "")).strip()
    if project:
        entity = await find_entity(ctx.session, ctx.user_id, project)
        if entity is None:
            return ToolOutput(f"No project called {project!r}.", summary="unknown project")
        query = query.where(or_(Task.project_entity_id == entity.id))
    rows = (await ctx.session.scalars(query.order_by(Task.due_at.nulls_last()))).all()
    if not rows:
        return ToolOutput("No open tasks.", summary="0 tasks")
    by_note: OrderedDict[uuid.UUID | None, list[str]] = OrderedDict()
    loose: list[str] = []
    for t in rows:
        line = f"To do: {t.title}" + (f", due {_day(t.due_at)}" if t.due_at else "")
        if t.note_id:
            by_note.setdefault(t.note_id, []).append(line)
        else:
            loose.append(line + " (added in chat)")
    notes = await _note_titles(ctx.session, {k for k in by_note if k is not None})
    results = _grouped_results(by_note, notes)
    if loose:
        results.append(
            {
                "type": "search_result",
                "source": "tasks:chat",
                "title": "Tasks added in chat",
                "content": [{"type": "text", "text": line} for line in loose],
                "citations": {"enabled": True},
            }
        )
    return ToolOutput(results, summary=f"{len(rows)} tasks")


# --- write_internal tools ---------------------------------------------------------------


async def _create_task(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    title = str(args.get("title", "")).strip()
    if not title:
        return ToolOutput("A task needs a title.", is_error=True, summary="empty title")
    task = Task(user_id=ctx.user_id, title=title[:500], due_at=parse_day(str(args.get("due", ""))))
    ctx.session.add(task)
    await ctx.session.flush()
    due = f", due {_day(task.due_at)}" if task.due_at else ""
    return ToolOutput(
        f"Created task: {task.title}{due}.", summary="task created", data={"task_id": str(task.id)}
    )


async def _save_note(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    title = str(args.get("title", "")).strip() or "Untitled"
    body = str(args.get("body", "")).strip()
    if not body:
        return ToolOutput("A note needs some text.", is_error=True, summary="empty note")
    item, created = await capture_text(
        ctx.session,
        user_id=ctx.user_id,
        kind=SourceKind.AGENT,
        text=f"# {title}\n\n{body}\n",
        external_ref=f"agent:{ctx.run_id}:{title[:80]}",
    )
    await ctx.session.flush()
    if created and ctx.enqueue is not None:
        await ctx.enqueue(item.id)
    message = (
        "Saved the note; it will be filed shortly." if created else "That note already exists."
    )
    return ToolOutput(
        message, summary="note saved" if created else "duplicate", data={"item_id": str(item.id)}
    )


def _schema(**props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


GET_ENTITY = Tool(
    name="get_entity",
    description=(
        "Look up a person, project, organisation, topic, area or place by name or alias. "
        "Returns what is known about it: current facts and how they changed over time, open "
        "promises with that person, how it relates to other entities, and the notes about it. "
        "Prefer this for questions about a specific person or project."
    ),
    input_schema=_schema(name={"type": "string", "description": "Name or alias, e.g. 'Priya'."}),
    risk=RiskLevel.READ,
    handler=_get_entity,
)

LIST_COMMITMENTS = Tool(
    name="list_commitments",
    description=(
        "List promises between the user and other people, with due dates and whether they are "
        "overdue. Use for 'what did I promise…', 'what am I waiting on…', 'what's overdue'."
    ),
    input_schema=_schema(
        status={"type": "string", "enum": ["open", "all"]},
        direction={
            "type": "string",
            "enum": ["any", "i_owe", "owed_to_me"],
            "description": "i_owe: promises the user made; owed_to_me: promises made to the user.",
        },
    ),
    risk=RiskLevel.READ,
    handler=_list_commitments,
)

LIST_TASKS = Tool(
    name="list_tasks",
    description="List the user's open tasks, optionally for one project ('' for all).",
    input_schema=_schema(project={"type": "string"}),
    risk=RiskLevel.READ,
    handler=_list_tasks,
)

CREATE_TASK = Tool(
    name="create_task",
    description="Add a task to the user's list. Only when the user asks for it.",
    input_schema=_schema(
        title={"type": "string"},
        due={"type": "string", "description": "YYYY-MM-DD, or '' for none."},
    ),
    risk=RiskLevel.WRITE_INTERNAL,
    handler=_create_task,
)

SAVE_NOTE = Tool(
    name="save_note",
    description=(
        "Save a new note to the user's knowledge base (it is then filed and organised). Only "
        "when the user asks you to remember or save something."
    ),
    input_schema=_schema(title={"type": "string"}, body={"type": "string"}),
    risk=RiskLevel.WRITE_INTERNAL,
    handler=_save_note,
)


def graph_tools() -> list[Tool]:
    return [GET_ENTITY, LIST_COMMITMENTS, LIST_TASKS, CREATE_TASK, SAVE_NOTE]
