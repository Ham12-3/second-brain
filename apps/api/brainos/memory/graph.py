"""Apply organiser output to the knowledge graph.

- Entities are matched on name and aliases before new ones are created.
- Facts are never deleted. A conflicting fact supersedes the current one when it is newer
  (by valid_from, then note date); an older conflicting fact is stored as already superseded.
- Tasks and commitments are de-duplicated per note and never deleted (the user may have
  changed their status). Note-entity edges and episodes are a derived index of the note and
  are rebuilt each time the note is organised.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import (
    CommitmentDirection,
    CommitmentStatus,
    EntityType,
    EpisodeKind,
    ParaBucket,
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
from brainos.memory.organiser import KnownEntity, Organised

SELF_NAMES = {"me", "i", "myself", "the user", "user", "author", "you"}
# Predicates that naturally hold several values at once never supersede each other.
MULTI_VALUED = {
    "alias", "attendee", "child", "decision", "goal", "interest", "member", "participant",
    "risk", "skill", "tag", "team_member", "works_with", "tool", "feature",
}  # fmt: skip
MAX_KNOWN_ENTITIES = 50
FACTS_PER_KNOWN_ENTITY = 6


def normalise(name: str) -> str:
    cleaned = re.sub(r"[^\w\s&'.-]", " ", name.casefold())
    return re.sub(r"\s+", " ", cleaned).strip()


def snake(predicate: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", predicate.casefold()).strip("_")[:120] or "related_to"


def parse_day(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value.strip()[:10]), time(), tzinfo=UTC)
    except ValueError:
        return None


@dataclass
class ApplyReport:
    entities_created: int = 0
    entities_matched: int = 0
    facts_added: int = 0
    facts_superseded: int = 0
    tasks_added: int = 0
    commitments_added: int = 0
    episodes: int = 0
    skipped: list[str] = field(default_factory=list)


# --- context for the organiser -------------------------------------------------------------

_KNOWN_SQL = text(
    """
    SELECT e.id, e.name, e.type, e.aliases
    FROM entities e
    WHERE e.user_id = :user_id AND e.deleted_at IS NULL
      AND (
        strpos(:body, lower(e.name)) > 0
        -- people are often named by first name only ("Marta" for Marta Silva)
        OR (e.type = 'person' AND length(split_part(e.name, ' ', 1)) > 2
            AND strpos(:body, lower(split_part(e.name, ' ', 1))) > 0)
        OR EXISTS (
          SELECT 1 FROM unnest(e.aliases) a
          WHERE length(a) > 1 AND strpos(:body, lower(a)) > 0
        )
      )
    LIMIT :limit
    """
)


async def known_entities_for(
    session: AsyncSession, user_id: uuid.UUID, title: str, body: str
) -> list[KnownEntity]:
    """Existing entities named in the note, with their current facts."""
    haystack = f"{title}\n{body}".casefold()
    rows = (
        await session.execute(
            _KNOWN_SQL, {"user_id": user_id, "body": haystack, "limit": MAX_KNOWN_ENTITIES}
        )
    ).all()
    known: list[KnownEntity] = []
    for entity_id, name, type_, aliases in rows:
        terms = [name, *aliases]
        if str(type_) == EntityType.PERSON.value and " " in name.strip():
            terms.append(name.split()[0])
        if not any(re.search(rf"\b{re.escape(t.casefold())}\b", haystack) for t in terms if t):
            continue
        facts = (
            await session.execute(
                select(Fact.predicate, Fact.object_text)
                .where(Fact.subject_entity_id == entity_id, Fact.is_current)
                .order_by(Fact.created_at.desc())
                .limit(FACTS_PER_KNOWN_ENTITY)
            )
        ).all()
        known.append(KnownEntity(name, str(type_), list(aliases), [(p, v) for p, v in facts]))
    return known


async def para_refs(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    refs = await session.scalars(
        select(Note.para_ref)
        .where(
            Note.user_id == user_id,
            Note.para_ref.is_not(None),
            Note.para_ref != "",
            Note.deleted_at.is_(None),
        )
        .distinct()
        .order_by(Note.para_ref)
        .limit(100)
    )
    return [r for r in refs if r]


# --- entity resolution -----------------------------------------------------------------------

_ALIAS_MATCH = text(
    "EXISTS (SELECT 1 FROM unnest(entities.aliases) AS a WHERE lower(a) = ANY(:keys))"
)


class Resolver:
    """Find-or-create entities, caching by normalised name for the current note."""

    def __init__(self, session: AsyncSession, user_id: uuid.UUID, report: ApplyReport) -> None:
        self.session = session
        self.user_id = user_id
        self.report = report
        self.by_name: dict[str, Entity] = {}

    def lookup(self, name: str) -> Entity | None:
        return self.by_name.get(normalise(name))

    async def _find(self, names: list[str], type_: EntityType | None) -> Entity | None:
        keys = sorted({normalise(n) for n in names if n.strip()})
        if not keys:
            return None
        # Query on raw lowercased names too: normalise() drops punctuation the DB keeps.
        lookups = sorted({*keys, *(n.casefold().strip() for n in names if n.strip())})
        rows = await self.session.scalars(
            select(Entity)
            .where(
                Entity.user_id == self.user_id,
                Entity.deleted_at.is_(None),
                func.lower(Entity.name).in_(lookups) | _ALIAS_MATCH.bindparams(keys=lookups),
            )
            .order_by(Entity.created_at, Entity.id)
        )
        matches = [
            e
            for e in rows
            if normalise(e.name) in keys or set(keys) & {normalise(a) for a in e.aliases}
        ]
        if not matches:
            return None
        same_type = [e for e in matches if type_ is not None and e.type == type_]
        return (same_type or matches)[0]

    async def _unique_first_name(self, first: str) -> Entity | None:
        """'Marta' -> Marta Silva, but only when exactly one person has that first name."""
        rows = (
            await self.session.scalars(
                select(Entity).where(
                    Entity.user_id == self.user_id,
                    Entity.deleted_at.is_(None),
                    Entity.type == EntityType.PERSON,
                    func.lower(func.split_part(Entity.name, " ", 1)) == first.casefold(),
                )
            )
        ).all()
        return rows[0] if len(rows) == 1 else None

    async def resolve(
        self,
        name: str,
        type_: EntityType,
        aliases: list[str] | None = None,
        description: str = "",
    ) -> Entity | None:
        name = name.strip()
        if not name or normalise(name) in SELF_NAMES:
            return None
        aliases = [
            a.strip() for a in aliases or [] if a.strip() and normalise(a) != normalise(name)
        ]
        cached = self.lookup(name) or next(
            (self.lookup(a) for a in aliases if self.lookup(a)), None
        )
        entity = cached or await self._find([name, *aliases], type_)
        if entity is None and type_ is EntityType.PERSON and " " not in name:
            entity = await self._unique_first_name(name)
        if entity is None:
            entity = Entity(
                user_id=self.user_id,
                type=type_,
                name=name,
                aliases=sorted(set(aliases)),
                description=description.strip() or None,
            )
            self.session.add(entity)
            await self.session.flush()
            self.report.entities_created += 1
        else:
            if cached is None:
                self.report.entities_matched += 1
            known = {normalise(entity.name), *(normalise(a) for a in entity.aliases)}
            new_aliases = [a for a in [name, *aliases] if normalise(a) not in known]
            if new_aliases:
                entity.aliases = sorted({*entity.aliases, *new_aliases})
            if not entity.description and description.strip():
                entity.description = description.strip()
        for n in [name, *aliases, entity.name]:
            self.by_name[normalise(n)] = entity
        return entity


# --- applying ----------------------------------------------------------------------------------


async def _add_fact(
    session: AsyncSession,
    note: Note,
    subject: Entity,
    predicate: str,
    value: str,
    valid_from: datetime | None,
    report: ApplyReport,
) -> None:
    value = value.strip()
    if not value:
        return
    existing = (
        await session.scalars(
            select(Fact).where(Fact.subject_entity_id == subject.id, Fact.predicate == predicate)
        )
    ).all()
    if any(normalise(f.object_text) == normalise(value) for f in existing):
        return  # already known (current or historical)
    fact = Fact(
        user_id=note.user_id,
        subject_entity_id=subject.id,
        predicate=predicate,
        object_text=value,
        valid_from=valid_from,
        source_note_id=note.id,
    )
    session.add(fact)
    await session.flush()
    report.facts_added += 1
    if predicate in MULTI_VALUED:
        return
    current = [f for f in existing if f.is_current]
    epoch = datetime.min.replace(tzinfo=UTC)
    for old in current:
        if (valid_from or epoch) >= (old.valid_from or epoch):
            old.is_current = False
            old.superseded_by_id = fact.id
            old.valid_to = valid_from
            report.facts_superseded += 1
        else:
            # The new fact is older than what we already know: keep it, as history.
            fact.is_current = False
            fact.superseded_by_id = old.id
            fact.valid_to = old.valid_from
            break


async def apply_organised(
    session: AsyncSession, note: Note, organised: Organised, organiser_version: str
) -> ApplyReport:
    report = ApplyReport()
    resolver = Resolver(session, note.user_id, report)
    note_date = note.occurred_at or note.created_at

    # 1. PARA (unless the user set it by hand).
    if not note.para_locked:
        note.para_bucket = ParaBucket(organised.para_bucket)
        note.para_ref = organised.para_ref or None
        note.para_entity_id = None
        if organised.para_ref and note.para_bucket in (ParaBucket.PROJECT, ParaBucket.AREA):
            kind = EntityType.PROJECT if note.para_bucket is ParaBucket.PROJECT else EntityType.AREA
            para_entity = await resolver.resolve(organised.para_ref, kind)
            note.para_entity_id = para_entity.id if para_entity else None

    # 2. Entities and the note's edges to them (rebuilt).
    await session.execute(delete(NoteEntity).where(NoteEntity.note_id == note.id))
    edges: dict[uuid.UUID, str] = {}
    if note.para_entity_id:
        edges[note.para_entity_id] = "about"
    for raw in organised.entities:
        try:
            kind = EntityType(raw["type"])
        except ValueError:
            continue
        entity = await resolver.resolve(
            raw["name"], kind, raw.get("aliases"), raw.get("description", "")
        )
        if entity is None:
            continue
        relation = "about" if raw.get("relation") == "about" else "mentions"
        if edges.get(entity.id) != "about":
            edges[entity.id] = relation
    session.add_all(
        NoteEntity(user_id=note.user_id, note_id=note.id, entity_id=eid, relation=rel)
        for eid, rel in edges.items()
    )
    await session.flush()

    # 3. Facts.
    for raw in organised.facts:
        subject = resolver.lookup(raw["subject"])
        if subject is None:
            report.skipped.append(f"fact about unknown subject {raw['subject']!r}")
            continue
        valid_from = parse_day(raw.get("valid_from")) or note_date
        await _add_fact(
            session, note, subject, snake(raw["predicate"]), raw["value"], valid_from, report
        )

    # 4. Links between entities.
    for raw in organised.links:
        a, b = resolver.lookup(raw["subject"]), resolver.lookup(raw["object"])
        if a is None or b is None or a.id == b.id:
            continue
        relation = snake(raw["relation"])
        exists = await session.scalar(
            select(EntityLink.id).where(
                EntityLink.from_entity_id == a.id,
                EntityLink.to_entity_id == b.id,
                EntityLink.relation == relation,
            )
        )
        if exists is None:
            session.add(
                EntityLink(
                    user_id=note.user_id,
                    from_entity_id=a.id,
                    to_entity_id=b.id,
                    relation=relation,
                    source_note_id=note.id,
                )
            )

    # 5. Tasks (never deleted; de-duplicated per note).
    for raw in organised.tasks:
        title = raw["title"].strip()
        if not title:
            continue
        exists = await session.scalar(
            select(Task.id).where(Task.note_id == note.id, func.lower(Task.title) == title.lower())
        )
        if exists is None:
            project = note.para_entity_id if note.para_bucket is ParaBucket.PROJECT else None
            session.add(
                Task(
                    user_id=note.user_id,
                    title=title,
                    due_at=parse_day(raw.get("due")),
                    note_id=note.id,
                    project_entity_id=project,
                )
            )
            report.tasks_added += 1

    # 6. Commitments (never deleted; de-duplicated per note).
    for raw in organised.commitments:
        description = raw["description"].strip()
        if not description:
            continue
        exists = await session.scalar(
            select(Commitment.id).where(
                Commitment.source_note_id == note.id,
                func.lower(Commitment.description) == description.lower(),
            )
        )
        if exists is not None:
            continue
        person = resolver.lookup(raw["counterparty"]) or await resolver.resolve(
            raw["counterparty"], EntityType.PERSON
        )
        session.add(
            Commitment(
                user_id=note.user_id,
                direction=CommitmentDirection(raw["direction"]),
                counterparty_entity_id=person.id if person else None,
                counterparty_name=person.name if person else raw["counterparty"].strip() or "?",
                description=description,
                due_at=parse_day(raw.get("due")),
                status=CommitmentStatus.OPEN,
                source_note_id=note.id,
            )
        )
        report.commitments_added += 1

    # 7. Episodes (rebuilt from the note).
    await session.execute(delete(Episode).where(Episode.source_note_id == note.id))
    for raw in organised.episodes:
        title = raw["title"].strip()
        if not title:
            continue
        episode = Episode(
            user_id=note.user_id,
            kind=EpisodeKind(raw["kind"]),
            title=title,
            occurred_at=parse_day(raw.get("date")) or note_date,
            source_note_id=note.id,
        )
        session.add(episode)
        await session.flush()
        seen: set[uuid.UUID] = set()
        for name in raw.get("participants", []):
            entity = resolver.lookup(name)
            if entity and entity.id not in seen:
                seen.add(entity.id)
                session.add(
                    EpisodeEntity(user_id=note.user_id, episode_id=episode.id, entity_id=entity.id)
                )
        report.episodes += 1

    note.organised_at = datetime.now(UTC)
    note.organiser_version = organiser_version
    await session.flush()
    return report


async def find_entity(session: AsyncSession, user_id: uuid.UUID, name: str) -> Entity | None:
    """Look an entity up by name or alias; fall back to a partial name match."""
    exact = await Resolver(session, user_id, ApplyReport())._find([name], None)
    if exact is not None:
        return exact
    needle = f"%{normalise(name)}%"
    if len(needle) < 5:
        return None
    note_count = (
        select(func.count())
        .select_from(NoteEntity)
        .where(NoteEntity.entity_id == Entity.id)
        .scalar_subquery()
    )
    return await session.scalar(
        select(Entity)
        .where(
            Entity.user_id == user_id,
            Entity.deleted_at.is_(None),
            func.lower(Entity.name).like(needle),
        )
        .order_by(note_count.desc())
        .limit(1)
    )
