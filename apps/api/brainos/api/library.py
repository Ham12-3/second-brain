"""Browse and edit the library: notes by PARA, entities, tasks and commitments."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.api.auth import CurrentUser
from brainos.config import Settings
from brainos.db.enums import (
    CommitmentDirection,
    CommitmentStatus,
    EntityType,
    ParaBucket,
    TaskStatus,
)
from brainos.db.models import (
    Commitment,
    Entity,
    EntityLink,
    Episode,
    EpisodeEntity,
    Fact,
    Note,
    NoteEntity,
    Task,
)
from brainos.memory.embeddings import get_embedder
from brainos.memory.search import SearchConfig, hybrid_search, ranked_notes
from brainos.memory.write import edit_note

router = APIRouter(tags=["library"])
Reindex = Callable[[uuid.UUID], Awaitable[None]]
Bucket = Literal["project", "area", "resource", "archive", "unsorted"]


def _sessionmaker(request: Request) -> Callable[[], AsyncSession]:
    maker: Callable[[], AsyncSession] = request.app.state.db.sessionmaker
    return maker


# --- notes -------------------------------------------------------------------------------------


class NoteSummary(BaseModel):
    id: uuid.UUID
    title: str
    summary: str | None
    para_bucket: ParaBucket | None
    para_ref: str | None
    source_path: str | None
    occurred_at: datetime | None
    updated_at: datetime


class EntityRef(BaseModel):
    id: uuid.UUID
    name: str
    type: EntityType
    relation: str | None = None


class NoteDetail(NoteSummary):
    body: str
    revision: int
    para_locked: bool
    organised_at: datetime | None
    entities: list[EntityRef]


class ParaGroup(BaseModel):
    bucket: Bucket
    ref: str | None
    count: int


def _summary(note: Note) -> NoteSummary:
    return NoteSummary.model_validate(note, from_attributes=True)


@router.get("/notes", response_model=list[NoteSummary])
async def list_notes(
    request: Request,
    user: CurrentUser,
    bucket: Bucket | None = None,
    ref: Annotated[str | None, Query(max_length=200)] = None,
    q: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[NoteSummary]:
    settings: Settings = request.app.state.settings
    async with _sessionmaker(request)() as session:
        filters = [Note.user_id == user.id, Note.deleted_at.is_(None)]
        if bucket == "unsorted":
            filters.append(Note.para_bucket.is_(None))
        elif bucket is not None:
            filters.append(Note.para_bucket == ParaBucket(bucket))
        if ref:
            filters.append(func.lower(Note.para_ref) == ref.lower())
        if q and q.strip():
            hits = await hybrid_search(
                session,
                user.id,
                q,
                get_embedder(settings),
                limit=100,
                config=SearchConfig.from_settings(settings),
            )
            order = ranked_notes(hits)
            notes = {
                n.id: n
                for n in await session.scalars(select(Note).where(Note.id.in_(order), *filters))
            }
            ranked = [notes[i] for i in order if i in notes]
            return [_summary(n) for n in ranked[offset : offset + limit]]
        rows = await session.scalars(
            select(Note)
            .where(*filters)
            .order_by(func.coalesce(Note.occurred_at, Note.updated_at).desc(), Note.id)
            .offset(offset)
            .limit(limit)
        )
        return [_summary(n) for n in rows]


@router.get("/para", response_model=list[ParaGroup])
async def para_overview(request: Request, user: CurrentUser) -> list[ParaGroup]:
    async with _sessionmaker(request)() as session:
        rows = await session.execute(
            select(Note.para_bucket, Note.para_ref, func.count())
            .where(Note.user_id == user.id, Note.deleted_at.is_(None))
            .group_by(Note.para_bucket, Note.para_ref)
            .order_by(Note.para_bucket, Note.para_ref)
        )
        return [ParaGroup(bucket=b.value if b else "unsorted", ref=r, count=c) for b, r, c in rows]


async def _note_detail(session: AsyncSession, note: Note) -> NoteDetail:
    rows = await session.execute(
        select(Entity, NoteEntity.relation)
        .join(NoteEntity, NoteEntity.entity_id == Entity.id)
        .where(NoteEntity.note_id == note.id, Entity.deleted_at.is_(None))
        .order_by(NoteEntity.relation, Entity.name)
    )
    entities = [EntityRef(id=e.id, name=e.name, type=e.type, relation=r) for e, r in rows]
    return NoteDetail(
        **_summary(note).model_dump(),
        body=note.body,
        revision=note.revision,
        para_locked=note.para_locked,
        organised_at=note.organised_at,
        entities=entities,
    )


async def _own_note(session: AsyncSession, user_id: uuid.UUID, note_id: uuid.UUID) -> Note:
    note = await session.scalar(
        select(Note).where(Note.id == note_id, Note.user_id == user_id, Note.deleted_at.is_(None))
    )
    if note is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    return note


class Passage(BaseModel):
    context: str  # the heading path the passage sits under
    text: str


class SearchResult(BaseModel):
    note_id: uuid.UUID
    title: str
    date: datetime
    para_bucket: ParaBucket | None
    passages: list[Passage]


@router.get("/search", response_model=list[SearchResult])
async def search(
    request: Request,
    user: CurrentUser,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
) -> list[SearchResult]:
    """Hybrid search returning the matching passages, grouped by note in rank order (what
    the agent's search_memory sees; used by the BrainOS MCP server)."""
    settings: Settings = request.app.state.settings
    async with _sessionmaker(request)() as session:
        hits = await hybrid_search(
            session,
            user.id,
            q,
            get_embedder(settings),
            limit=limit,
            config=SearchConfig.from_settings(settings),
        )
        rows = await session.execute(
            select(Note.id, Note.para_bucket).where(Note.id.in_({h.note_id for h in hits}))
        )
        buckets = {note_id: bucket for note_id, bucket in rows}
    grouped: dict[uuid.UUID, SearchResult] = {}
    for hit in hits:
        result = grouped.setdefault(
            hit.note_id,
            SearchResult(
                note_id=hit.note_id,
                title=hit.note_title,
                date=hit.note_date,
                para_bucket=buckets.get(hit.note_id),
                passages=[],
            ),
        )
        result.passages.append(Passage(context=hit.context, text=hit.content))
    return list(grouped.values())


@router.get("/notes/{note_id}", response_model=NoteDetail)
async def get_note(note_id: uuid.UUID, request: Request, user: CurrentUser) -> NoteDetail:
    async with _sessionmaker(request)() as session:
        return await _note_detail(session, await _own_note(session, user.id, note_id))


class NoteEdit(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, max_length=500_000)
    para_bucket: ParaBucket | None = None
    para_ref: str | None = Field(default=None, max_length=200)


@router.patch("/notes/{note_id}", response_model=NoteDetail)
async def update_note(
    note_id: uuid.UUID, body: NoteEdit, request: Request, user: CurrentUser
) -> NoteDetail:
    async with _sessionmaker(request)() as session:
        note = await _own_note(session, user.id, note_id)
        text_changed = await edit_note(
            session,
            note,
            title=body.title,
            body=body.body,
            para_bucket=body.para_bucket,
            para_ref=body.para_ref,
        )
        await session.commit()
        await session.refresh(note)  # updated_at is set by the database
        detail = await _note_detail(session, note)
    if text_changed:
        reindex: Reindex = request.app.state.reindex
        await reindex(note_id)
    return detail


# --- entities ----------------------------------------------------------------------------------


class EntitySummary(BaseModel):
    id: uuid.UUID
    name: str
    type: EntityType
    aliases: list[str]
    description: str | None
    note_count: int


class FactOut(BaseModel):
    id: uuid.UUID
    predicate: str
    value: str
    valid_from: datetime | None
    valid_to: datetime | None
    is_current: bool
    source_note_id: uuid.UUID | None


class LinkOut(BaseModel):
    relation: str
    direction: Literal["out", "in"]
    entity: EntityRef


class TimelineEntry(BaseModel):
    kind: Literal["note", "meeting", "decision", "conversation", "event"]
    title: str
    at: datetime
    note_id: uuid.UUID | None


class CommitmentOut(BaseModel):
    id: uuid.UUID
    direction: CommitmentDirection
    counterparty_name: str
    counterparty_entity_id: uuid.UUID | None
    description: str
    due_at: datetime | None
    status: CommitmentStatus
    overdue: bool
    source_note_id: uuid.UUID | None


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    status: TaskStatus
    due_at: datetime | None
    note_id: uuid.UUID | None
    project_entity_id: uuid.UUID | None


class EntityDetail(EntitySummary):
    facts: list[FactOut]
    links: list[LinkOut]
    notes: list[NoteSummary]
    timeline: list[TimelineEntry]
    commitments: list[CommitmentOut]
    tasks: list[TaskOut]


def _ref(e: Entity) -> EntityRef:
    return EntityRef(id=e.id, name=e.name, type=e.type)


def _commitment_out(c: Commitment, now: datetime) -> CommitmentOut:
    overdue = c.status is CommitmentStatus.OPEN and c.due_at is not None and c.due_at < now
    return CommitmentOut(
        id=c.id,
        direction=c.direction,
        counterparty_name=c.counterparty_name,
        counterparty_entity_id=c.counterparty_entity_id,
        description=c.description,
        due_at=c.due_at,
        status=c.status,
        overdue=overdue,
        source_note_id=c.source_note_id,
    )


@router.get("/entities", response_model=list[EntitySummary])
async def list_entities(
    request: Request,
    user: CurrentUser,
    type: EntityType | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[EntitySummary]:
    note_count = (
        select(func.count())
        .select_from(NoteEntity)
        .where(NoteEntity.entity_id == Entity.id)
        .scalar_subquery()
    )
    query = select(Entity, note_count).where(Entity.user_id == user.id, Entity.deleted_at.is_(None))
    if type is not None:
        query = query.where(Entity.type == type)
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        query = query.where(
            or_(
                func.lower(Entity.name).like(like),
                func.lower(func.array_to_string(Entity.aliases, " ")).like(like),
            )
        )
    async with _sessionmaker(request)() as session:
        rows = await session.execute(query.order_by(note_count.desc(), Entity.name).limit(limit))
        return [
            EntitySummary(
                id=e.id,
                name=e.name,
                type=e.type,
                aliases=list(e.aliases),
                description=e.description,
                note_count=count,
            )
            for e, count in rows
        ]


@router.get("/entities/{entity_id}", response_model=EntityDetail)
async def get_entity(entity_id: uuid.UUID, request: Request, user: CurrentUser) -> EntityDetail:
    now = datetime.now(UTC)
    async with _sessionmaker(request)() as session:
        entity = await session.scalar(
            select(Entity).where(
                Entity.id == entity_id, Entity.user_id == user.id, Entity.deleted_at.is_(None)
            )
        )
        if entity is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Entity not found")

        facts = (
            await session.scalars(
                select(Fact)
                .where(Fact.subject_entity_id == entity.id)
                .order_by(Fact.is_current.desc(), Fact.predicate, Fact.valid_from.desc())
            )
        ).all()

        links: list[LinkOut] = []
        out_rows = await session.execute(
            select(EntityLink.relation, Entity)
            .join(Entity, Entity.id == EntityLink.to_entity_id)
            .where(EntityLink.from_entity_id == entity.id, Entity.deleted_at.is_(None))
        )
        links += [
            LinkOut(
                relation=r, direction="out", entity=EntityRef(id=e.id, name=e.name, type=e.type)
            )
            for r, e in out_rows
        ]
        in_rows = await session.execute(
            select(EntityLink.relation, Entity)
            .join(Entity, Entity.id == EntityLink.from_entity_id)
            .where(EntityLink.to_entity_id == entity.id, Entity.deleted_at.is_(None))
        )
        links += [LinkOut(relation=r, direction="in", entity=_ref(e)) for r, e in in_rows]

        notes = (
            await session.scalars(
                select(Note)
                .join(NoteEntity, NoteEntity.note_id == Note.id)
                .where(NoteEntity.entity_id == entity.id, Note.deleted_at.is_(None))
                .order_by(func.coalesce(Note.occurred_at, Note.updated_at).desc())
                .limit(100)
            )
        ).all()
        episodes = (
            await session.scalars(
                select(Episode)
                .join(EpisodeEntity, EpisodeEntity.episode_id == Episode.id)
                .where(EpisodeEntity.entity_id == entity.id)
            )
        ).all()
        timeline = [
            TimelineEntry(
                kind=ep.kind.value, title=ep.title, at=ep.occurred_at, note_id=ep.source_note_id
            )
            for ep in episodes
        ]
        episode_notes = {ep.source_note_id for ep in episodes}
        # Only dated notes belong on a timeline; undated ones (profiles, references) would
        # otherwise show up under their import date.
        timeline += [
            TimelineEntry(kind="note", title=n.title, at=n.occurred_at, note_id=n.id)
            for n in notes
            if n.id not in episode_notes and n.occurred_at is not None
        ]
        timeline.sort(key=lambda t: t.at, reverse=True)

        commitments = (
            await session.scalars(
                select(Commitment)
                .where(Commitment.counterparty_entity_id == entity.id)
                .order_by(Commitment.status, Commitment.due_at.nulls_last())
            )
        ).all()
        tasks = (
            await session.scalars(
                select(Task)
                .where(Task.project_entity_id == entity.id)
                .order_by(Task.status, Task.due_at.nulls_last())
            )
        ).all()

        return EntityDetail(
            id=entity.id,
            name=entity.name,
            type=entity.type,
            aliases=list(entity.aliases),
            description=entity.description,
            note_count=len(notes),
            facts=[
                FactOut(
                    id=f.id,
                    predicate=f.predicate,
                    value=f.object_text,
                    valid_from=f.valid_from,
                    valid_to=f.valid_to,
                    is_current=f.is_current,
                    source_note_id=f.source_note_id,
                )
                for f in facts
            ],
            links=links,
            notes=[_summary(n) for n in notes],
            timeline=timeline,
            commitments=[_commitment_out(c, now) for c in commitments],
            tasks=[TaskOut.model_validate(t, from_attributes=True) for t in tasks],
        )


# --- commitments and tasks ---------------------------------------------------------------------


@router.get("/commitments", response_model=list[CommitmentOut])
async def list_commitments(
    request: Request,
    user: CurrentUser,
    status_filter: Annotated[
        Literal["open", "done", "cancelled", "all"], Query(alias="status")
    ] = "open",
) -> list[CommitmentOut]:
    now = datetime.now(UTC)
    query = select(Commitment).where(Commitment.user_id == user.id)
    if status_filter != "all":
        query = query.where(Commitment.status == CommitmentStatus(status_filter))
    async with _sessionmaker(request)() as session:
        rows = await session.scalars(query.order_by(Commitment.due_at.nulls_last()))
        return [_commitment_out(c, now) for c in rows]


class StatusIn(BaseModel):
    status: str


@router.patch("/commitments/{commitment_id}", response_model=CommitmentOut)
async def update_commitment(
    commitment_id: uuid.UUID, body: StatusIn, request: Request, user: CurrentUser
) -> CommitmentOut:
    try:
        new_status = CommitmentStatus(body.status)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown status") from exc
    async with _sessionmaker(request)() as session:
        c = await session.scalar(
            select(Commitment).where(Commitment.id == commitment_id, Commitment.user_id == user.id)
        )
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Commitment not found")
        c.status = new_status
        c.completed_at = datetime.now(UTC) if new_status is CommitmentStatus.DONE else None
        await session.commit()
        return _commitment_out(c, datetime.now(UTC))


@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(
    request: Request,
    user: CurrentUser,
    status_filter: Annotated[
        Literal["todo", "doing", "done", "cancelled", "open", "all"], Query(alias="status")
    ] = "open",
) -> list[TaskOut]:
    query = select(Task).where(Task.user_id == user.id)
    if status_filter == "open":
        query = query.where(Task.status.in_([TaskStatus.TODO, TaskStatus.DOING]))
    elif status_filter != "all":
        query = query.where(Task.status == TaskStatus(status_filter))
    async with _sessionmaker(request)() as session:
        rows = await session.scalars(query.order_by(Task.due_at.nulls_last(), Task.created_at))
        return [TaskOut.model_validate(t, from_attributes=True) for t in rows]


@router.patch("/tasks/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: uuid.UUID, body: StatusIn, request: Request, user: CurrentUser
) -> TaskOut:
    try:
        new_status = TaskStatus(body.status)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown status") from exc
    async with _sessionmaker(request)() as session:
        task = await session.scalar(select(Task).where(Task.id == task_id, Task.user_id == user.id))
        if task is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        task.status = new_status
        task.completed_at = datetime.now(UTC) if new_status is TaskStatus.DONE else None
        await session.commit()
        return TaskOut.model_validate(task, from_attributes=True)
