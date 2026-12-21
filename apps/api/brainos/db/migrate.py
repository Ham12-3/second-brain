"""Alembic helpers.

Two migration branches are applied together:
- ours, in brainos/db/migrations/versions
- Procrastinate's (the job queue), shipped inside the procrastinate package as the
  `procrastinate` branch. Upgrading procrastinate brings its new revisions automatically.

Always upgrade to `heads` (plural). Procrastinate's downgrades are irreversible, so tests
and evals reset by dropping the schema rather than downgrading.
"""

from __future__ import annotations

import os
from pathlib import Path

import procrastinate.contrib.alembic as procrastinate_alembic
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

API_DIR = Path(__file__).resolve().parents[2]
OUR_VERSIONS = API_DIR / "brainos" / "db" / "migrations" / "versions"
PROCRASTINATE_VERSIONS = Path(procrastinate_alembic.__file__).parent / "versions"

# Tables owned by Procrastinate; excluded from autogenerate and drift checks.
EXTERNAL_TABLE_PREFIXES = ("procrastinate_",)


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    if type_ == "table" and name is not None:
        return not name.startswith(EXTERNAL_TABLE_PREFIXES)
    return True


def alembic_config(db_url: str | None = None, *, configure_logger: bool = True) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option(
        "version_locations", os.pathsep.join([str(OUR_VERSIONS), str(PROCRASTINATE_VERSIONS)])
    )
    if db_url:
        cfg.attributes["db_url"] = db_url
    cfg.attributes["configure_logger"] = configure_logger
    return cfg


def upgrade(db_url: str | None = None, *, configure_logger: bool = True) -> None:
    command.upgrade(alembic_config(db_url, configure_logger=configure_logger), "heads")


def reset_database(db_url: str) -> None:
    """Drop everything in the public schema and rebuild it from migrations. Destructive."""
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    upgrade(db_url, configure_logger=False)


def make_migration(message: str) -> None:
    command.revision(
        alembic_config(),
        message=message,
        autogenerate=True,
        head=_our_head(),
        version_path=str(OUR_VERSIONS),
    )


def _our_head() -> str:
    # New revisions go on our branch, never on procrastinate's.
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config())
    ours = [h for h in script.get_heads() if not h.startswith("procrastinate")]
    if len(ours) != 1:
        raise RuntimeError(f"expected one brainos head, found {ours}")
    return ours[0]
