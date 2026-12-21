from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import (
    CommitmentDirection,
    EntityType,
    ParaBucket,
    SourceKind,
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
    User,
)
from brainos.memory.graph import apply_organised, known_entities_for, normalise, para_refs
from brainos.memory.organiser import (
    ClaudeOrganiser,
    KnownEntity,
    NoteInput,
    Organised,
    render_input,
)
from brainos.memory.write import WriteDeps, capture_text, process_item

V = "organise.v1+test"


def organised(**overrides: Any) -> Organised:
    base: dict[str, Any] = {
        "para": {"bucket": "resource", "ref": ""},
        "entities": [],
        "facts": [],
        "links": [],
        "tasks": [],
        "commitments": [],
        "episodes": [],
    }
    base.update(overrides)
    return Organised.from_json(base)


def ent(
    name: str, type_: str = "person", aliases: list[str] | None = None, **kw: str
) -> dict[str, Any]:
    return {
        "name": name,
        "type": type_,
        "aliases": aliases or [],
        "description": kw.get("description", ""),
        "relation": kw.get("relation", "mentions"),
    }


async def note(session: AsyncSession, user: User, deps: WriteDeps, path: str, text: str) -> Note:
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.VAULT_IMPORT, text=text, external_ref=path
    )
    return await process_item(session, item.id, deps)


async def entities(session: AsyncSession) -> list[Entity]:
    return list((await session.scalars(select(Entity).order_by(Entity.name))).all())


async def test_apply_builds_para_entities_tasks_commitments_episodes(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    n = await note(session, user, write_deps, "k.md", "---\ndate: 2026-05-02\n---\n# Call\n\nx")
    report = await apply_organised(
        session,
        n,
        organised(
            para={"bucket": "project", "ref": "Kestrel"},
            entities=[
                ent("Marta Silva", aliases=["Marta"], description="Designer.", relation="about"),
                ent("Mapbox", "organisation"),
                ent("me"),  # the user must never become an entity
            ],
            links=[{"subject": "Marta Silva", "relation": "co founder of", "object": "Kestrel"}],
            tasks=[{"title": "Send Figma access", "due": "2026-05-08"}],
            commitments=[
                {
                    "direction": "i_owe",
                    "counterparty": "Marta",
                    "description": "Figma access",
                    "due": "2026-05-08",
                },
                {
                    "direction": "owed_to_me",
                    "counterparty": "Marta Silva",
                    "description": "Three logo concepts",
                    "due": "2026-05-20",
                },
            ],
            episodes=[
                {
                    "kind": "meeting",
                    "title": "Kestrel call",
                    "date": "",
                    "participants": ["Marta", "Nobody Known"],
                }
            ],
        ),
        V,
    )
    assert n.para_bucket is ParaBucket.PROJECT and n.para_ref == "Kestrel"
    names = {(e.name, e.type) for e in await entities(session)}
    assert names == {
        ("Kestrel", EntityType.PROJECT),
        ("Marta Silva", EntityType.PERSON),
        ("Mapbox", EntityType.ORGANISATION),
    }
    assert report.entities_created == 3
    marta = next(e for e in await entities(session) if e.name == "Marta Silva")
    assert marta.aliases == ["Marta"] and marta.description == "Designer."

    edges = dict((await session.execute(select(NoteEntity.entity_id, NoteEntity.relation))).all())
    assert edges[marta.id] == "about" and edges[n.para_entity_id] == "about"
    link = await session.scalar(select(EntityLink))
    assert link is not None and link.relation == "co_founder_of"

    task = await session.scalar(select(Task))
    assert task is not None and task.project_entity_id == n.para_entity_id
    assert task.due_at == datetime(2026, 5, 8, tzinfo=UTC)
    commitments = (await session.scalars(select(Commitment).order_by(Commitment.due_at))).all()
    assert [(c.direction, c.counterparty_entity_id) for c in commitments] == [
        (CommitmentDirection.I_OWE, marta.id),
        (CommitmentDirection.OWED_TO_ME, marta.id),
    ]
    episode = await session.scalar(select(Episode))
    assert episode is not None and episode.occurred_at == n.occurred_at  # fell back to note date
    participants = (await session.scalars(select(EpisodeEntity.entity_id))).all()
    assert participants == [marta.id]
    assert n.organised_at is not None and n.organiser_version == V


async def test_entities_are_matched_by_alias_and_case_not_duplicated(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    a = await note(session, user, write_deps, "a.md", "# A\n\nPriya Shah leads data.")
    await apply_organised(session, a, organised(entities=[ent("Priya Shah", aliases=["Priya"])]), V)
    b = await note(session, user, write_deps, "b.md", "# B\n\npriya approved it.")
    report = await apply_organised(
        session, b, organised(entities=[ent("priya", aliases=["P. Shah"])]), V
    )
    people = await entities(session)
    assert [e.name for e in people] == ["Priya Shah"]
    assert sorted(people[0].aliases) == ["P. Shah", "Priya"]  # no case-only duplicates
    assert report.entities_matched == 1 and report.entities_created == 0


async def test_newer_conflicting_fact_supersedes_and_both_are_kept(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    old = await note(session, user, write_deps, "o.md", "---\ndate: 2026-01-12\n---\n# O\n\nx")
    new = await note(session, user, write_deps, "n.md", "---\ndate: 2026-04-14\n---\n# N\n\ny")
    atlas = [ent("Atlas", "project")]
    fact = {"subject": "Atlas", "predicate": "Launch date", "valid_from": ""}
    await apply_organised(
        session, old, organised(entities=atlas, facts=[{**fact, "value": "2026-06-30"}]), V
    )
    report = await apply_organised(
        session, new, organised(entities=atlas, facts=[{**fact, "value": "2026-09-15"}]), V
    )
    facts = (await session.scalars(select(Fact).order_by(Fact.valid_from))).all()
    assert [(f.object_text, f.is_current) for f in facts] == [
        ("2026-06-30", False),
        ("2026-09-15", True),
    ]
    assert facts[0].superseded_by_id == facts[1].id
    assert facts[0].valid_to == datetime(2026, 4, 14, tzinfo=UTC)
    assert facts[1].predicate == "launch_date"
    assert report.facts_superseded == 1

    # Seeing the same value again adds nothing.
    again = await apply_organised(
        session, new, organised(entities=atlas, facts=[{**fact, "value": "2026-09-15"}]), V
    )
    assert again.facts_added == 0


async def test_older_fact_imported_later_is_stored_as_history(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    new = await note(session, user, write_deps, "n.md", "---\ndate: 2026-04-18\n---\n# N\n\ny")
    old = await note(session, user, write_deps, "o.md", "---\ndate: 2026-03-01\n---\n# O\n\nx")
    kestrel = [ent("Kestrel", "project")]
    fact = {"subject": "Kestrel", "predicate": "backend", "valid_from": ""}
    await apply_organised(
        session, new, organised(entities=kestrel, facts=[{**fact, "value": "Supabase"}]), V
    )
    await apply_organised(
        session, old, organised(entities=kestrel, facts=[{**fact, "value": "Firebase"}]), V
    )
    current = await session.scalar(select(Fact).where(Fact.is_current))
    history = await session.scalar(select(Fact).where(Fact.is_current.is_(False)))
    assert current is not None and current.object_text == "Supabase"
    assert history is not None and history.object_text == "Firebase"
    assert history.superseded_by_id == current.id


async def test_multi_valued_predicates_do_not_supersede(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    n = await note(session, user, write_deps, "r.md", "# R\n\nrisks")
    facts = [
        {"subject": "Atlas", "predicate": "risk", "value": "CRM data quality", "valid_from": ""},
        {"subject": "Atlas", "predicate": "risk", "value": "Single on-call", "valid_from": ""},
    ]
    await apply_organised(session, n, organised(entities=[ent("Atlas", "project")], facts=facts), V)
    assert await session.scalar(select(func.count()).where(Fact.is_current)) == 2


async def test_hand_set_para_is_kept_and_reorganising_rebuilds_derived_data(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    n = await note(session, user, write_deps, "h.md", "# H\n\nx")
    n.para_bucket, n.para_ref, n.para_locked = ParaBucket.AREA, "Health", True
    first = organised(
        para={"bucket": "resource", "ref": ""},
        entities=[ent("Dr Ellis")],
        tasks=[{"title": "Book re-check", "due": ""}],
        episodes=[
            {
                "kind": "meeting",
                "title": "GP visit",
                "date": "2026-03-18",
                "participants": ["Dr Ellis"],
            }
        ],
    )
    await apply_organised(session, n, first, V)
    assert (n.para_bucket, n.para_ref) == (ParaBucket.AREA, "Health")

    task = await session.scalar(select(Task))
    assert task is not None
    task.status = TaskStatus.DONE  # the user ticked it off
    await apply_organised(session, n, first, V)  # e.g. after an edit
    assert await session.scalar(select(func.count()).select_from(Task)) == 1
    assert task.status is TaskStatus.DONE
    assert await session.scalar(select(func.count()).select_from(Episode)) == 1
    assert await session.scalar(select(func.count()).select_from(NoteEntity)) == 1


async def test_known_entities_and_para_refs_give_the_organiser_context(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    n = await note(session, user, write_deps, "a.md", "---\ndate: 2026-01-01\n---\n# A\n\nx")
    await apply_organised(
        session,
        n,
        organised(
            para={"bucket": "project", "ref": "Atlas"},
            entities=[ent("Ben Okafor", aliases=["Ben"]), ent("Al")],
            facts=[
                {
                    "subject": "Ben Okafor",
                    "predicate": "location",
                    "value": "Manchester",
                    "valid_from": "",
                }
            ],
        ),
        V,
    )
    known = await known_entities_for(
        session, user.id, "Sync", "Ben said the Atlas build is also late"
    )
    by_name = {k.name: k for k in known}
    assert set(by_name) == {"Ben Okafor", "Atlas"}  # "Al" must not match inside "also"
    assert by_name["Ben Okafor"].facts == [("location", "Manchester")]
    assert await para_refs(session, user.id) == ["Atlas"]


def test_render_input_and_normalise() -> None:
    text = render_input(
        NoteInput(
            title="Call",
            body="Body",
            date=date(2026, 5, 2),
            known_entities=[
                KnownEntity("Marta Silva", "person", ["Marta"], [("role", "designer")])
            ],
            para_refs=["Kestrel"],
        )
    )
    assert "- Marta Silva (person); also called Marta; current facts: role = designer" in text
    assert "<note_date>2026-05-02</note_date>" in text
    assert "<projects_and_areas_in_use>Kestrel</projects_and_areas_in_use>" in text
    assert normalise("  Dr  Ellis! ") == "dr ellis"


@dataclass
class StubBlock:
    text: str
    type: str = "text"


@dataclass
class StubMessage:
    content: list[StubBlock]
    stop_reason: str = "end_turn"


class StubStream:
    def __init__(self, message: StubMessage) -> None:
        self.message = message

    async def __aenter__(self) -> StubStream:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def get_final_message(self) -> StubMessage:
        return self.message


@dataclass
class StubMessages:
    message: StubMessage
    calls: list[dict[str, Any]] = field(default_factory=list)

    def stream(self, **kwargs: Any) -> StubStream:
        self.calls.append(kwargs)
        return StubStream(self.message)


async def test_claude_organiser_uses_structured_output_and_parses() -> None:
    payload = {
        "para": {"bucket": "area", "ref": " Health "},
        "entities": [ent("Dr Ellis")],
        "facts": [],
        "links": [],
        "tasks": [],
        "commitments": [],
        "episodes": [],
    }
    stub = StubMessages(StubMessage([StubBlock(json.dumps(payload))]))
    organiser = ClaudeOrganiser(type("C", (), {"messages": stub})(), "claude-haiku-5-5")  # type: ignore[arg-type]
    result = await organiser.organise(NoteInput("GP", "BP 138/88", None))
    assert result is not None and result.para_ref == "Health"
    call = stub.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "untrusted data" in call["system"][0]["text"]

    refused = StubMessages(StubMessage([], stop_reason="refusal"))
    organiser = ClaudeOrganiser(type("C", (), {"messages": refused})(), "m")  # type: ignore[arg-type]
    assert await organiser.organise(NoteInput("x", "y", None)) is None


@dataclass
class FakeOrganiser:
    """Puts every note in project 'Atlas' and records the context it was given."""

    seen: list[NoteInput] = field(default_factory=list)

    async def organise(self, note_input: NoteInput) -> Organised:
        self.seen.append(note_input)
        return organised(
            para={"bucket": "project", "ref": "Atlas"},
            entities=[ent("Priya Shah", aliases=["Priya"])],
        )


async def test_inline_import_organises_each_note_with_growing_context(
    tmp_path: Any,
    sessionmaker: Any,
    session: AsyncSession,
    user: User,
    write_deps: WriteDeps,
) -> None:
    from dataclasses import replace

    from brainos.ingest.vault import import_folder

    (tmp_path / "a.md").write_text("# A\n\nPriya Shah kicked off Atlas.")
    (tmp_path / "b.md").write_text("# B\n\nPriya signed off the budget.")
    fake = FakeOrganiser()
    deps = replace(write_deps, organiser=fake)  # type: ignore[arg-type]
    report = await import_folder(sessionmaker, user.id, tmp_path, deps=deps)
    assert (report.processed, report.organised, report.organise_failed) == (2, 2, [])
    # The second note sees what the first one created.
    assert [k.name for k in fake.seen[1].known_entities] == ["Priya Shah"]
    assert fake.seen[1].para_refs == ["Atlas"]
    assert [e.name for e in await entities(session)] == ["Atlas", "Priya Shah"]


async def test_edit_keeps_revision_locks_para_and_reindexes(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    from brainos.db.enums import EditedBy
    from brainos.db.models import Chunk, NoteRevision
    from brainos.memory.search import hybrid_search
    from brainos.memory.write import edit_note, reindex_note

    n = await note(session, user, write_deps, "e.md", "# Shed\n\nPaint it green.")
    unchanged = await edit_note(session, n, title="Shed", body=n.body)
    assert unchanged is False and n.revision == 1

    changed = await edit_note(
        session,
        n,
        body="Paint it blue.\n\nSee [[Garden]].",
        para_bucket=ParaBucket.AREA,
        para_ref="Home",
    )
    assert changed is True and n.revision == 2
    assert (n.para_bucket, n.para_ref, n.para_locked) == (ParaBucket.AREA, "Home", True)
    revision = await session.scalar(select(NoteRevision).where(NoteRevision.note_id == n.id))
    assert revision is not None and "green" in revision.body
    assert revision.edited_by is EditedBy.USER

    await reindex_note(session, n, write_deps)
    contents = (await session.scalars(select(Chunk.content).where(Chunk.note_id == n.id))).all()
    assert any("blue" in c for c in contents) and not any("green" in c for c in contents)
    hits = await hybrid_search(session, user.id, "paint blue", None)
    assert hits and hits[0].note_id == n.id


async def test_names_with_punctuation_resolve_to_one_entity(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    a = await note(session, user, write_deps, "a.md", "# A\n\nx")
    b = await note(session, user, write_deps, "b.md", "# B\n\ny")
    for n in (a, b):
        await apply_organised(
            session,
            n,
            organised(entities=[ent("Atlas: Phase 1", "project"), ent("O'Brien & Co.")]),
            V,
        )
    assert sorted(e.name for e in await entities(session)) == ["Atlas: Phase 1", "O'Brien & Co."]


async def test_first_name_resolves_to_the_only_person_with_it(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    a = await note(session, user, write_deps, "a.md", "# A\n\nMet Marta Silva in Porto.")
    await apply_organised(session, a, organised(entities=[ent("Marta Silva")]), V)
    b = await note(session, user, write_deps, "b.md", "# B\n\nCall with Marta about logos.")
    known = await known_entities_for(session, user.id, b.title, b.body)
    assert [k.name for k in known] == ["Marta Silva"]  # offered to the organiser
    await apply_organised(session, b, organised(entities=[ent("Marta")]), V)
    assert [e.name for e in await entities(session)] == ["Marta Silva"]

    # With two people called Sam, a bare "Sam" stays ambiguous and becomes its own entity.
    c = await note(session, user, write_deps, "c.md", "# C\n\nSam Lee and Sam Park.")
    await apply_organised(session, c, organised(entities=[ent("Sam Lee"), ent("Sam Park")]), V)
    d = await note(session, user, write_deps, "d.md", "# D\n\nSam said hi.")
    await apply_organised(session, d, organised(entities=[ent("Sam")]), V)
    assert "Sam" in [e.name for e in await entities(session)]
