"""Shared fixtures.

Tests run against a real Postgres + pgvector (docker compose locally, a service container
in CI). The schema is built once per session with Alembic, so the migrations themselves
are tested. Each test runs inside a transaction that is rolled back afterwards.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from brainos.config import Environment, Settings
from brainos.db.models import User

API_DIR = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DB = "postgresql+psycopg://brainos:brainos@localhost:5433/brainos_test"


def _test_db_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB)


def alembic_config(db_url: str) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["db_url"] = db_url
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def test_db_url() -> str:
    return _test_db_url()


@pytest.fixture(scope="session")
def migrated_db(test_db_url: str) -> Iterator[str]:
    """Rebuild the test schema from scratch with the real migrations."""
    cfg = alembic_config(test_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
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
