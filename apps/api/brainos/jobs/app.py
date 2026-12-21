"""The Procrastinate app (job queue on Postgres, ADR 0003)."""

from __future__ import annotations

import procrastinate

from brainos.config import get_settings

INGEST_QUEUE = "ingest"
AGENTS_QUEUE = "agents"  # scheduled briefs and reviews


def _conninfo() -> str:
    # Procrastinate talks to psycopg directly, without SQLAlchemy's driver prefix.
    return str(get_settings().database_url).replace("postgresql+psycopg://", "postgresql://", 1)


queue = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=_conninfo()),
    import_paths=["brainos.jobs.tasks"],
)
