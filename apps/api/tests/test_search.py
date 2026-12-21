from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import EntityType, SourceKind
from brainos.db.models import Entity, Note, NoteEntity, User
from brainos.memory.search import SearchConfig, entities_in_query, hybrid_search, ranked_notes
from brainos.memory.write import WriteDeps, capture_text, process_item

NOW = datetime(2026, 12, 1, tzinfo=UTC)


async def add_note(
    session: AsyncSession, user: User, deps: WriteDeps, path: str, text: str
) -> Note:
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.VAULT_IMPORT, text=text, external_ref=path
    )
    return await process_item(session, item.id, deps)


async def corpus(session: AsyncSession, user: User, deps: WriteDeps) -> dict[str, Note]:
    notes = {
        "atlas": await add_note(
            session,
            user,
            deps,
            "projects/atlas.md",
            "---\ndate: 2026-11-20\n---\n# Project Atlas\n\n## Decisions\n\n"
            "We chose Postgres with pgvector for the knowledge graph.\n\n"
            "## Risks\n\nBudget approval from finance may slip to March.",
        ),
        "garden": await add_note(
            session,
            user,
            deps,
            "areas/garden.md",
            "---\ndate: 2026-05-01\n---\n# Garden\n\nPlant tomatoes after the last frost in May.",
        ),
        "dentist": await add_note(
            session,
            user,
            deps,
            "areas/health.md",
            "---\ndate: 2026-10-01\n---\n# Health\n\nDentist appointment booked for 14 January.",
        ),
    }
    return notes


async def test_question_with_extra_words_still_finds_the_note(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    notes = await corpus(session, user, write_deps)
    hits = await hybrid_search(
        session, user.id, "Which database did we pick for the knowledge graph?", write_deps.embedder
    )
    assert hits[0].note_id == notes["atlas"].id
    assert hits[0].context == "Project Atlas > Decisions"
    assert hits[0].keyword_rank == 1


async def test_heading_context_is_searchable(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    await corpus(session, user, write_deps)
    hits = await hybrid_search(session, user.id, "atlas risks", write_deps.embedder)
    assert hits[0].context == "Project Atlas > Risks"


async def test_results_only_include_own_live_notes(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    notes = await corpus(session, user, write_deps)
    other = User(email="other@example.com")
    session.add(other)
    await session.flush()
    await add_note(session, other, write_deps, "x.md", "# Other\n\nDentist appointment in June.")
    await session.execute(update(Note).where(Note.id == notes["dentist"].id).values(deleted_at=NOW))

    hits = await hybrid_search(session, user.id, "dentist appointment", write_deps.embedder)
    assert all(h.note_id != notes["dentist"].id for h in hits)
    assert all(h.note_title != "Other" for h in hits)


async def test_recency_breaks_ties_between_identical_notes(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    old = await add_note(
        session, user, write_deps, "old.md", "---\ndate: 2024-01-01\n---\nStand-up moved to 9:30."
    )
    new = await add_note(
        session, user, write_deps, "new.md", "---\ndate: 2026-11-30\n---\nStand-up moved to 9:30!"
    )
    hits = await hybrid_search(session, user.id, "stand-up time", write_deps.embedder, now=NOW)
    assert ranked_notes(hits)[:2] == [new.id, old.id]


async def test_entity_mentions_boost_linked_notes(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    a = await add_note(session, user, write_deps, "a.md", "# One\n\nQuarterly planning notes.")
    b = await add_note(session, user, write_deps, "b.md", "# Two\n\nQuarterly planning notes!")
    priya = Entity(user_id=user.id, type=EntityType.PERSON, name="Priya Shah", aliases=["Priya"])
    session.add(priya)
    await session.flush()
    session.add(NoteEntity(user_id=user.id, note_id=b.id, entity_id=priya.id))
    await session.flush()

    config = SearchConfig(recency_weight=0.0)
    plain = await hybrid_search(
        session, user.id, "quarterly planning", write_deps.embedder, config=config
    )
    boosted = await hybrid_search(
        session, user.id, "quarterly planning with priya", write_deps.embedder, config=config
    )
    assert set(ranked_notes(plain)[:2]) == {a.id, b.id}
    assert ranked_notes(boosted)[0] == b.id


async def test_entity_match_needs_whole_words(session: AsyncSession, user: User) -> None:
    al = Entity(user_id=user.id, type=EntityType.PERSON, name="Al")
    session.add(al)
    await session.flush()
    assert await entities_in_query(session, user.id, "we also met") == set()
    assert await entities_in_query(session, user.id, "met Al today") == {al.id}


async def test_per_note_cap(session: AsyncSession, user: User, write_deps: WriteDeps) -> None:
    sections = "\n\n".join(
        f"## Part {i}\n\nRoadmap milestone {i} for the launch." for i in range(6)
    )
    note = await add_note(session, user, write_deps, "long.md", f"# Launch\n\n{sections}")
    hits = await hybrid_search(
        session,
        user.id,
        "launch roadmap milestone",
        write_deps.embedder,
        config=SearchConfig(max_chunks_per_note=2),
    )
    assert [h.note_id for h in hits] == [note.id, note.id]


async def test_empty_query_and_empty_corpus(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    assert await hybrid_search(session, user.id, "   ", write_deps.embedder) == []
    assert await hybrid_search(session, user.id, "anything", write_deps.embedder) == []
