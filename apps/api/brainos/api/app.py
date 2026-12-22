"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache

from fastapi import FastAPI, Request
from pydantic import BaseModel
from sqlalchemy import text

from brainos import __version__
from brainos.agent.orchestrator import Orchestrator
from brainos.api import approvals, auth, briefs, capture, chat, library, runs
from brainos.api.auth import LoginThrottle
from brainos.api.briefs import EnqueueBrief
from brainos.api.capture import Enqueue
from brainos.api.chat import OrchestratorFactory
from brainos.api.library import Reindex
from brainos.config import Environment, Settings, get_settings
from brainos.db.models import EMBEDDING_DIMENSIONS
from brainos.db.session import Database
from brainos.integrations.tool_source import build_tool_source
from brainos.logs import configure_logging
from brainos.storage import LocalBlobStore
from brainos.tools.mcp_registry import ToolSource


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    database: str


def check_settings(settings: Settings) -> None:
    """Fail fast on configuration that would corrupt data."""
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} but the database column is "
            f"vector({EMBEDDING_DIMENSIONS}). Changing it needs a migration and a re-embed."
        )
    if settings.environment is Environment.PRODUCTION:
        missing = [
            name
            for name, value in (
                ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
                ("WEB_PASSWORD_HASH", settings.web_password_hash),
                ("SESSION_SECRET", settings.session_secret),
                ("SERVICE_TOKEN", settings.service_token),
            )
            if value is None
        ]
        if missing:
            raise RuntimeError(f"Production needs {', '.join(missing)} set in .env")
        for name, secret in (
            ("SESSION_SECRET", settings.session_secret),
            ("SERVICE_TOKEN", settings.service_token),
        ):
            assert secret is not None
            if len(secret.get_secret_value()) < 32:
                raise RuntimeError(f"{name} is too short for production: use 32+ random characters")


async def _no_reindex(note_id: object) -> None:
    return None


async def _no_brief(user_id: object, run: object) -> None:
    return None


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
    orchestrator_factory: OrchestratorFactory | None = None,
    enqueue: Enqueue | None = None,
    reindex: Reindex | None = None,
    tool_source: ToolSource | None = None,
    enqueue_brief: EnqueueBrief | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    check_settings(settings)
    resolved_settings = settings

    @cache
    def default_factory() -> Orchestrator:
        from brainos.agent.factory import build_orchestrator

        return build_orchestrator(resolved_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, settings.secret_values())
        db = database or Database.from_settings(settings)
        app.state.db = db
        app.state.settings = settings
        app.state.login_throttle = LoginThrottle.from_settings(settings)
        app.state.orchestrator_factory = orchestrator_factory or default_factory
        app.state.blobs = LocalBlobStore(settings.blob_dir)
        app.state.tool_source = tool_source or build_tool_source(settings)
        try:
            if enqueue is not None:
                app.state.enqueue = enqueue
                app.state.reindex = reindex or _no_reindex
                app.state.enqueue_brief = enqueue_brief or _no_brief
                yield
            else:
                # Captures and edits are processed by the worker: the API only queues jobs.
                from brainos.jobs.app import queue
                from brainos.jobs.tasks import (
                    enqueue_brief as queue_brief,
                )
                from brainos.jobs.tasks import (
                    enqueue_process_item,
                    enqueue_reindex_note,
                )

                async with queue.open_async():
                    app.state.enqueue = enqueue_process_item
                    app.state.reindex = reindex or enqueue_reindex_note
                    app.state.enqueue_brief = enqueue_brief or queue_brief
                    yield
        finally:
            if database is None:
                await db.dispose()

    app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(chat.router)
    app.include_router(capture.router)
    app.include_router(library.router)
    app.include_router(approvals.router)
    app.include_router(briefs.router)
    app.include_router(runs.router)

    @app.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        db: Database = request.app.state.db
        try:
            async with db.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_status = "ok"
        except Exception:
            db_status = "unavailable"
        return HealthResponse(
            status="ok" if db_status == "ok" else "degraded",
            app=settings.app_name,
            version=__version__,
            database=db_status,
        )

    return app


def app() -> FastAPI:
    """Entry point for `uvicorn brainos.api.app:app --factory`."""
    return create_app()
