"""Schema tests: the migration matches the models and the DB features we rely on work."""

from __future__ import annotations

import hashlib

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from brainos.db.base import Base
from brainos.db.enums import EntityType, ItemStatus, SourceKind
from brainos.db.migrate import include_name
from brainos.db.models import EMBEDDING_DIMENSIONS, Chunk, Entity, Item, Note, Source, User


def _diff(conn: Connection) -> list[object]:
    ctx = MigrationContext.configure(
        conn, opts={"compare_type": True, "include_name": include_name}
    )
    return list(compare_metadata(ctx, Base.metadata))


async def test_migrations_match_models(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        diff = await conn.run_sync(_diff)
    assert diff == [], f"models and migrations differ: {diff}"


async def test_every_table_except_users_has_user_id() -> None:
    missing = [
        t.name for t in Base.metadata.sorted_tables if t.name != "users" and "user_id" not in t.c
    ]
    assert missing == []


async def test_pgvector_and_indexes_exist(session: AsyncSession) -> None:
    ext = await session.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
    assert ext is not None
    indexes = set(
        (
            await session.scalars(text("SELECT indexname FROM pg_indexes WHERE tablename='chunks'"))
        ).all()
    )
    assert {"ix_chunks_embedding_hnsw", "ix_chunks_tsv"} <= indexes


async def _make_item(session: AsyncSession, user: User, body: str) -> Item:
    source = Source(user_id=user.id, kind=SourceKind.VAULT_IMPORT, external_ref="notes/a.md")
    session.add(source)
    await session.flush()
    item = Item(
        user_id=user.id,
        source_id=source.id,
        content_type="text/markdown",
        raw_text=body,
        content_hash=hashlib.sha256(body.encode()).hexdigest(),
    )
    session.add(item)
    await session.flush()
    return item


async def test_item_defaults_and_duplicate_capture_rejected(
    session: AsyncSession, user: User
) -> None:
    item = await _make_item(session, user, "hello")
    await session.refresh(item)
    assert item.status is ItemStatus.INBOX
    assert item.attempts == 0

    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            await _make_item(session, user, "hello")


async def test_enum_check_constraint_rejects_unknown_values(
    session: AsyncSession, user: User
) -> None:
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            await session.execute(
                text("INSERT INTO sources (user_id, kind) VALUES (:u, 'carrier_pigeon')"),
                {"u": user.id},
            )


async def test_chunk_fts_and_vector_search(session: AsyncSession, user: User) -> None:
    item = await _make_item(session, user, "body")
    note = Note(user_id=user.id, item_id=item.id, title="Atlas", slug="atlas", body="...")
    session.add(note)
    await session.flush()

    def unit(i: int) -> list[float]:
        v = [0.0] * EMBEDDING_DIMENSIONS
        v[i] = 1.0
        return v

    session.add_all(
        [
            Chunk(
                user_id=user.id,
                note_id=note.id,
                ordinal=0,
                context="Project Atlas > Decisions",
                content="We chose Postgres for the knowledge graph.",
                token_count=8,
                embedding=unit(0),
                embedding_model="test",
            ),
            Chunk(
                user_id=user.id,
                note_id=note.id,
                ordinal=1,
                context="Project Atlas > Risks",
                content="Budget approval may slip to March.",
                token_count=6,
                embedding=unit(1),
                embedding_model="test",
            ),
        ]
    )
    await session.flush()

    # Keyword search hits the generated tsvector (stemming: "chose" vs "choosing" both -> "chose").
    fts = await session.scalars(
        select(Chunk.ordinal).where(
            Chunk.tsv.bool_op("@@")(text("websearch_to_tsquery('english', 'postgres graph')"))
        )
    )
    assert fts.all() == [0]

    # Title/heading context is searchable too, and weighted.
    by_context = await session.scalars(
        select(Chunk.ordinal).where(
            Chunk.tsv.bool_op("@@")(text("websearch_to_tsquery('english', 'risks')"))
        )
    )
    assert by_context.all() == [1]

    # Cosine nearest neighbour.
    nearest = await session.scalar(
        select(Chunk.ordinal).order_by(Chunk.embedding.cosine_distance(unit(1))).limit(1)
    )
    assert nearest == 1


async def test_entity_names_unique_case_insensitively(session: AsyncSession, user: User) -> None:
    session.add(
        Entity(user_id=user.id, type=EntityType.PERSON, name="Ada Lovelace", aliases=["Ada"])
    )
    await session.flush()
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(Entity(user_id=user.id, type=EntityType.PERSON, name="ada lovelace"))
            await session.flush()


async def test_enum_check_constraints_match_the_enums(session: AsyncSession) -> None:
    """Autogenerate doesn't compare CHECK constraints, so a new enum value needs a hand-written
    migration (ADR 0005). This catches a forgotten one."""
    import re

    from sqlalchemy import Enum as SAEnum

    rows = await session.execute(
        text("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c'")
    )
    constraints = {name: definition for name, definition in rows}
    checked = 0
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, SAEnum) and not column.type.native_enum:
                name = f"ck_{table.name}_{column.type.name}"
                assert name in constraints, f"missing CHECK constraint {name}"
                allowed = set(re.findall(r"'([^']*)'::", constraints[name]))
                assert allowed == set(column.type.enums), f"{name} out of date with the enum"
                checked += 1
    assert checked >= 15
