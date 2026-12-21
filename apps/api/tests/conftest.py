"""Shared fixtures.

Tests run against a real Postgres + pgvector (docker compose locally, a service container
in CI). The schema is built once per session with Alembic, so the migrations themselves
are tested. Each test runs inside a transaction that is rolled back afterwards.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from brainos.config import Environment, Settings
from brainos.db.migrate import reset_database
from brainos.db.models import EMBEDDING_DIMENSIONS, User
from brainos.ingest.summarise import ExtractiveSummariser
from brainos.memory.embeddings import FakeEmbedder
from brainos.memory.write import WriteDeps

DEFAULT_TEST_DB = "postgresql+psycopg://brainos:brainos@localhost:5433/brainos_test"


def _test_db_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB)


@pytest.fixture(scope="session")
def test_db_url() -> str:
    return _test_db_url()


@pytest.fixture(scope="session")
def migrated_db(test_db_url: str) -> Iterator[str]:
    """Rebuild the test schema from scratch with the real migrations."""
    reset_database(test_db_url)
    yield test_db_url


@pytest.fixture(scope="session")
def settings(migrated_db: str) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment=Environment.TEST,
        database_url=migrated_db,  # type: ignore[arg-type]
    )


@pytest.fixture(scope="session")
async def engine(migrated_db: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(migrated_db)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session whose work is rolled back at the end of the test, even after commit()."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        s = AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield s
        finally:
            await s.close()
            await trans.rollback()


@pytest.fixture
async def user(session: AsyncSession) -> User:
    u = User(email="me@example.com", display_name="Me")
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def sessionmaker(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """A session factory sharing the test's rolled-back connection (for code that commits)."""
    return async_sessionmaker(
        bind=session.bind, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


@pytest.fixture
def write_deps() -> WriteDeps:
    return WriteDeps(
        embedder=FakeEmbedder(EMBEDDING_DIMENSIONS),
        summariser=ExtractiveSummariser(),
        chunk_max_tokens=350,
    )
