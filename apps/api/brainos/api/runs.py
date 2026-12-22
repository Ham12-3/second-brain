"""Agent runs and what they cost: every model call BrainOS makes is a run (chat answers,
briefs, and the background summarise/enrich/organise/read calls via the usage meter)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select

from brainos.api.auth import CurrentUser
from brainos.db.enums import Channel, RunStatus, StepKind
from brainos.db.models import AgentRun, AgentStep

router = APIRouter(tags=["runs"])


class RunOut(BaseModel):
    id: uuid.UUID
    agent: str
    channel: Channel
    model: str
    prompt_version: str
    status: RunStatus
    input: str
    error: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: Decimal
    latency_ms: int | None
    started_at: datetime
    conversation_id: uuid.UUID | None


class StepOut(BaseModel):
    ordinal: int
    kind: StepKind
    name: str
    summary: str | None
    error: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: Decimal
    latency_ms: int | None


class RunDetail(RunOut):
    output: str | None
    steps: list[StepOut]


def _run_out(r: AgentRun, input_chars: int = 200) -> dict[str, Any]:
    return {
        "id": r.id,
        "agent": r.agent,
        "channel": r.channel,
        "model": r.model,
        "prompt_version": r.prompt_version,
        "status": r.status,
        "input": r.input[:input_chars],
        "error": r.error,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "cache_read_tokens": r.cache_read_tokens,
        "cache_write_tokens": r.cache_write_tokens,
        "cost_usd": r.cost_usd,
        "latency_ms": r.latency_ms,
        "started_at": r.started_at,
        "conversation_id": r.conversation_id,
    }


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    request: Request,
    user: CurrentUser,
    agent: Annotated[str | None, Query(max_length=64)] = None,
    run_status: Annotated[RunStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RunOut]:
    query = select(AgentRun).where(AgentRun.user_id == user.id)
    if agent:
        query = query.where(AgentRun.agent == agent)
    if run_status is not None:
        query = query.where(AgentRun.status == run_status)
    async with request.app.state.db.sessionmaker() as session:
        rows = await session.scalars(
            query.order_by(AgentRun.started_at.desc(), AgentRun.id).offset(offset).limit(limit)
        )
        return [RunOut(**_run_out(r)) for r in rows]


class DayCost(BaseModel):
    day: date
    runs: int
    cost_usd: Decimal


class GroupCost(BaseModel):
    name: str
    runs: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: Decimal


class Costs(BaseModel):
    days: int
    timezone: str
    total_usd: Decimal
    runs: int
    by_day: list[DayCost]
    by_agent: list[GroupCost]
    by_model: list[GroupCost]


@router.get("/runs/costs", response_model=Costs)
async def costs(
    request: Request, user: CurrentUser, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> Costs:
    tz: str = request.app.state.settings.timezone
    since = datetime.now(UTC) - timedelta(days=days)
    where = (AgentRun.user_id == user.id, AgentRun.started_at >= since)
    local_day = func.date(func.timezone(tz, AgentRun.started_at)).label("day")

    def grouped(column: Any) -> Any:
        return (
            select(
                column,
                func.count(),
                func.coalesce(func.sum(AgentRun.input_tokens), 0),
                func.coalesce(func.sum(AgentRun.output_tokens), 0),
                func.coalesce(func.sum(AgentRun.cache_read_tokens), 0),
                func.coalesce(func.sum(AgentRun.cache_write_tokens), 0),
                func.coalesce(func.sum(AgentRun.cost_usd), 0),
            )
            .where(*where)
            .group_by(column)
            .order_by(func.sum(AgentRun.cost_usd).desc())
        )

    async with request.app.state.db.sessionmaker() as session:
        by_day = [
            DayCost(day=d, runs=n, cost_usd=c)
            for d, n, c in await session.execute(
                select(local_day, func.count(), func.coalesce(func.sum(AgentRun.cost_usd), 0))
                .where(*where)
                .group_by(local_day)
                .order_by(local_day)
            )
        ]
        groups = {}
        for key, column in (("agent", AgentRun.agent), ("model", AgentRun.model)):
            groups[key] = [
                GroupCost(
                    name=name,
                    runs=n,
                    input_tokens=i,
                    output_tokens=o,
                    cache_read_tokens=cr,
                    cache_write_tokens=cw,
                    cost_usd=c,
                )
                for name, n, i, o, cr, cw, c in await session.execute(grouped(column))
            ]
    # Every day in the period, spend or not, so a chart of it reads correctly.
    spent = {d.day: d for d in by_day}
    today = datetime.now(ZoneInfo(tz)).date()
    by_day = [
        spent.get(day, DayCost(day=day, runs=0, cost_usd=Decimal(0)))
        for day in (today - timedelta(days=offset) for offset in range(days - 1, -1, -1))
    ]
    return Costs(
        days=days,
        timezone=tz,
        total_usd=sum((d.cost_usd for d in by_day), Decimal(0)),
        runs=sum(d.runs for d in by_day),
        by_day=by_day,
        by_agent=groups["agent"],
        by_model=groups["model"],
    )


@router.get("/runs/{run_id}", response_model=RunDetail)
async def get_run(run_id: uuid.UUID, request: Request, user: CurrentUser) -> RunDetail:
    async with request.app.state.db.sessionmaker() as session:
        run = await session.scalar(
            select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user.id)
        )
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
        steps = await session.scalars(
            select(AgentStep).where(AgentStep.run_id == run.id).order_by(AgentStep.ordinal)
        )
        return RunDetail(
            **_run_out(run, input_chars=4000),
            output=run.output,
            steps=[
                StepOut(
                    ordinal=s.ordinal,
                    kind=s.kind,
                    name=s.name,
                    summary=str((s.output or {}).get("summary") or "") or None,
                    error=s.error,
                    input_tokens=s.input_tokens,
                    output_tokens=s.output_tokens,
                    cache_read_tokens=s.cache_read_tokens,
                    cache_write_tokens=s.cache_write_tokens,
                    cost_usd=s.cost_usd,
                    latency_ms=s.latency_ms,
                )
                for s in steps
            ],
        )
