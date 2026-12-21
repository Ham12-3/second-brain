from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.db.enums import EditedBy, ItemStatus, SourceKind
from brainos.db.models import Chunk, Item, Note, NoteLink, NoteRevision, User
from brainos.ingest.vault import ImportReport, import_folder, iter_markdown_files, process_one
from brainos.memory.write import WriteDeps, capture_text, process_item, slugify


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


async def test_capture_is_idempotent_on_content(session: AsyncSession, user: User) -> None:
    item, created = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text="Buy milk\n"
    )
    again, created_again = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.MANUAL,
        text="Buy milk",  # same after cleaning
    )
    assert created and not created_again
    assert again.id == item.id
    assert item.status is ItemStatus.INBOX


async def test_process_item_creates_note_chunks_and_embeddings(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    text = "---\ndate: 2026-02-01\n---\n# Atlas\n\nIntro.\n\n## Decisions\n\nWe chose Postgres.\n"
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.VAULT_IMPORT, text=text, external_ref="p/a.md"
    )
    note = await process_item(session, item.id, write_deps)

    assert note.title == "Atlas"
    assert note.slug == "atlas"
    assert note.source_path == "p/a.md"
    assert note.summary == "Intro."
    assert note.occurred_at is not None
    chunks = (await session.scalars(select(Chunk).where(Chunk.note_id == note.id))).all()
    assert [c.context for c in chunks] == ["Atlas", "Atlas > Decisions"]
    assert all(c.embedding is not None and c.embedding_model == "fake-hashing-v1" for c in chunks)
    await session.refresh(item)
    assert item.status is ItemStatus.PROCESSED
    assert item.attempts == 1


async def test_reimport_updates_note_and_keeps_revision(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    first, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.VAULT_IMPORT,
        text="# A\n\nv1",
        external_ref="a.md",
    )
    note = await process_item(session, first.id, write_deps)
    second, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.VAULT_IMPORT,
        text="# A\n\nv2",
        external_ref="a.md",
    )
    updated = await process_item(session, second.id, write_deps)

    assert updated.id == note.id
    assert updated.revision == 2
    assert "v2" in updated.body
    revisions = (
        await session.scalars(select(NoteRevision).where(NoteRevision.note_id == note.id))
    ).all()
    assert [(r.revision, "v1" in r.body, r.edited_by) for r in revisions] == [
        (1, True, EditedBy.IMPORT)
    ]
    chunk_count = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.note_id == note.id)
    )
    assert chunk_count == 1  # old chunks replaced, not duplicated


async def test_wikilinks_resolve_in_either_import_order(
    session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    a, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.VAULT_IMPORT,
        text="# A\n\nSee [[Priya Shah]] and [[Missing Note]].",
        external_ref="a.md",
    )
    note_a = await process_item(session, a.id, write_deps)
    b, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.VAULT_IMPORT,
        text="Head of data.",
        external_ref="people/Priya Shah.md",
    )
    note_b = await process_item(session, b.id, write_deps)

    links = {
        link.target_text: link.to_note_id
        for link in await session.scalars(
            select(NoteLink).where(NoteLink.from_note_id == note_a.id)
        )
    }
    assert links == {"Priya Shah": note_b.id, "Missing Note": None}


async def test_import_folder_inline_skips_hidden_dirs_and_duplicates(
    tmp_path: Path,
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    write_deps: WriteDeps,
) -> None:
    write(tmp_path, "projects/atlas.md", "# Atlas\n\nKick-off notes.")
    write(tmp_path, "people/priya.md", "# Priya\n\nHead of data.")
    write(tmp_path, ".obsidian/workspace.md", "ignore me")
    write(tmp_path, "notes.txt", "not markdown")
    assert [p.name for p in iter_markdown_files(tmp_path)] == ["priya.md", "atlas.md"]

    report = await import_folder(sessionmaker, user.id, tmp_path, deps=write_deps)
    assert (report.found, report.captured, report.processed, report.failed) == (2, 2, 2, [])

    again = await import_folder(sessionmaker, user.id, tmp_path, deps=write_deps)
    assert (again.captured, again.duplicates) == (0, 2)


async def test_import_folder_can_enqueue_instead(
    tmp_path: Path, sessionmaker: async_sessionmaker[AsyncSession], user: User
) -> None:
    write(tmp_path, "a.md", "# A\n\nhello")
    queued: list[object] = []

    async def enqueue(item_id: object) -> None:
        queued.append(item_id)

    report = await import_folder(sessionmaker, user.id, tmp_path, deps=None, enqueue=enqueue)
    assert queued == report.item_ids and len(queued) == 1


class ExplodingEmbedder:
    model = "boom"
    dimensions = 1536

    async def embed(self, texts: object) -> list[list[float]]:
        raise RuntimeError("embedding service down, key sk-ant-api03-SECRETSECRETSECRET")


async def test_failure_marks_item_failed_and_redacts_error(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    write_deps: WriteDeps,
) -> None:
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text="# X\n\nbody", external_ref="x.md"
    )
    await session.commit()
    deps = WriteDeps(embedder=ExplodingEmbedder(), summariser=write_deps.summariser)

    report = ImportReport()
    await process_one(sessionmaker, item.id, deps, report)

    assert len(report.failed) == 1
    await session.refresh(item)
    assert item.status is ItemStatus.FAILED
    assert item.attempts == 1
    assert item.error is not None and "embedding service down" in item.error
    assert "SECRETSECRET" not in item.error
    # The half-written note was rolled back.
    assert await session.scalar(select(func.count()).select_from(Note)) == 0

    # Retrying after the fault clears works.
    await process_one(sessionmaker, item.id, write_deps)
    refreshed = await session.scalar(select(Item).where(Item.id == item.id))
    assert refreshed is not None
    await session.refresh(refreshed)
    assert refreshed.status is ItemStatus.PROCESSED
    assert refreshed.attempts == 2


@pytest.mark.parametrize(
    ("title", "slug"),
    [("Project Atlas: Q2!", "project-atlas-q2"), ("Café ☕", "cafe"), ("", "note")],
)
def test_slugify(title: str, slug: str) -> None:
    assert slugify(title) == slug
