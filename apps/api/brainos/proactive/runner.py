"""Glue between the schedule, the database and the brief writers (used by jobs, API and CLI)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.agent.factory import build_brief_writer
from brainos.agent.model import ChatModel
from brainos.agent.orchestrator import Orchestrator
from brainos.config import Settings
from brainos.db.enums import BriefKind
from brainos.db.models import Brief, User
from brainos.proactive.briefs import _existing, generate, should_generate
from brainos.proactive.schedule import DueRun, due_runs
from brainos.tools.mcp_registry import ToolSource


async def pending_runs(
    session: AsyncSession, settings: Settings, now: datetime
) -> list[tuple[uuid.UUID, DueRun]]:
    """Scheduled runs that are due now and not yet done, for every user."""
    runs = due_runs(settings, now)
    if not runs:
        return []
    out = []
    for user_id in await session.scalars(select(User.id)):
        for run in runs:
            if should_generate(await _existing(session, user_id, run.kind, run.period), now):
                out.append((user_id, run))
    return out


async def run_brief(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    source: ToolSource,
    *,
    user_id: uuid.UUID,
    run: DueRun,
    now: datetime,
    force: bool = False,
    model: ChatModel | None = None,
) -> Brief | None:
    async def writer(kind: BriefKind) -> Orchestrator:
        return build_brief_writer(settings, kind, source, model)

    async with sessionmaker() as session:
        return await generate(
            session,
            user_id=user_id,
            kind=run.kind,
            run=run,
            settings=settings,
            writer=writer,
            now=now,
            force=force,
        )
