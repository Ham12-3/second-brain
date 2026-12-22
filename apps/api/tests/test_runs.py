"""Phase 6: every model call is costed (usage meter) and visible through the runs API."""

from __future__ import annotations

import asyncio
import dataclasses
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brainos.agent import usage_meter
from brainos.api.app import create_app
from brainos.config import Settings
from brainos.db.enums import Channel, ItemStatus, RunStatus, SourceKind, StepKind
from brainos.db.models import AgentRun, AgentStep, User
from brainos.ingest.vault import process_one
from brainos.memory.write import WriteDeps, capture_text
from tests.test_api import SharedDb


def response(model: str = "claude-haiku-5-5", i: int = 1000, o: int = 200) -> Any:
    return SimpleNamespace(
        model=model,
        usage=SimpleNamespace(
            input_tokens=i,
            output_tokens=o,
            cache_read_input_tokens=None,
            cache_creation_input_tokens=0,
        ),
    )


def test_nothing_is_recorded_outside_a_metering_block() -> None:
    usage_meter.record("summarise", response(), time.monotonic())  # no error, no effect
    with usage_meter.metering() as calls:
        usage_meter.record("summarise", response(), time.monotonic(), "summarise.v1+abc")
    assert [(c.agent, c.usage.input_tokens, c.prompt_version) for c in calls] == [
        ("summarise", 1000, "summarise.v1+abc")
    ]


async def test_calls_in_child_tasks_are_counted() -> None:
    async def enrich_batch() -> None:
        usage_meter.record("enrich", response(), time.monotonic())

    with usage_meter.metering() as calls:
        await asyncio.gather(enrich_batch(), enrich_batch(), enrich_batch())
    assert len(calls) == 3


class MeteredSummariser:
    """Stands in for ClaudeSummariser: reports usage like the real one, optionally fails."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def summarise(self, title: str, body: str) -> str:
        usage_meter.record("summarise", response(), time.monotonic())
        if self.fail:
            raise RuntimeError("model overloaded")
        return "A summary."


async def test_processing_an_item_records_what_its_model_calls_cost(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    write_deps: WriteDeps,
) -> None:
    deps = dataclasses.replace(write_deps, summariser=MeteredSummariser())
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text="# Shed\n\nRoof felt."
    )
    await session.commit()
    assert await process_one(sessionmaker, item.id, deps) is not None

    run = await session.scalar(select(AgentRun).where(AgentRun.agent == "summarise"))
    assert run is not None
    assert run.channel is Channel.JOB and run.status is RunStatus.SUCCEEDED
    assert run.input == "Process: Shed" and run.input_tokens == 1000
    # Haiku 5.5: $0.10/M in, $0.50/M out.
    assert run.cost_usd == Decimal("0.000200")


async def test_a_failed_item_still_records_its_cost(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    write_deps: WriteDeps,
) -> None:
    deps = dataclasses.replace(write_deps, summariser=MeteredSummariser(fail=True))
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text="# Broken\n\nText."
    )
    await session.commit()
    with pytest.raises(RuntimeError):
        await process_one(sessionmaker, item.id, deps)
    await session.refresh(item)
    assert item.status is ItemStatus.FAILED
    run = await session.scalar(select(AgentRun).where(AgentRun.agent == "summarise"))
    assert run is not None and run.status is RunStatus.FAILED
    assert run.error is not None and "overloaded" in run.error and run.cost_usd > 0


# --- API ------------------------------------------------------------------------------------------

TOKEN = "runs-service-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def client(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    user: User,
) -> AsyncIterator[AsyncClient]:
    async def noop(item_id: uuid.UUID) -> None:
        return None

    app = create_app(
        settings.model_copy(update={"service_token": SecretStr(TOKEN)}),
        database=SharedDb(sessionmaker, engine),  # type: ignore[arg-type]
        enqueue=noop,
        reindex=noop,
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


def run_row(user: User, agent: str, started: str, cost: str, **over: Any) -> AgentRun:
    fields: dict[str, Any] = {
        "user_id": user.id,
        "agent": agent,
        "channel": Channel.WEB,
        "status": RunStatus.SUCCEEDED,
        "model": "claude-opus-5-5",
        "prompt_version": f"{agent}.v1+abc",
        "input": "What did we decide about maps? " * 20,
        "input_tokens": 1000,
        "output_tokens": 100,
        "cache_read_tokens": 500,
        "cost_usd": Decimal(cost),
        "started_at": datetime.fromisoformat(started),
    }
    return AgentRun(**{**fields, **over})


async def test_runs_list_detail_and_costs(
    client: AsyncClient, session: AsyncSession, user: User
) -> None:
    now = datetime.now(UTC)
    chat = run_row(user, "orchestrator", now.isoformat(), "0.020000")
    brief = run_row(user, "morning_brief", now.isoformat(), "0.050000", channel=Channel.JOB)
    enrich = run_row(
        user, "enrich", now.isoformat(), "0.000300", model="claude-haiku-5-5", channel=Channel.JOB
    )
    failed = run_row(
        user, "orchestrator", now.isoformat(), "0.001000", status=RunStatus.FAILED, error="boom"
    )
    old = run_row(user, "orchestrator", "2025-01-01T09:00:00+00:00", "9.000000")
    session.add_all([chat, brief, enrich, failed, old])
    await session.flush()
    session.add(
        AgentStep(
            user_id=user.id,
            run_id=chat.id,
            ordinal=0,
            kind=StepKind.TOOL_CALL,
            name="search_memory",
            output={"summary": "4 chunks from 2 notes", "note_ids": []},
            latency_ms=40,
        )
    )
    await session.flush()

    runs = (await client.get("/runs?limit=10", headers=AUTH)).json()
    assert len(runs) == 5 and len(runs[0]["input"]) == 200
    only = (await client.get("/runs?agent=orchestrator&status=failed", headers=AUTH)).json()
    assert [r["id"] for r in only] == [str(failed.id)]

    detail = (await client.get(f"/runs/{chat.id}", headers=AUTH)).json()
    assert detail["steps"][0]["name"] == "search_memory"
    assert detail["steps"][0]["summary"] == "4 chunks from 2 notes"
    assert len(detail["input"]) > 200
    assert (await client.get(f"/runs/{uuid.uuid4()}", headers=AUTH)).status_code == 404

    costs = (await client.get("/runs/costs?days=30", headers=AUTH)).json()
    assert len(costs["by_day"]) == 30  # every day, so charts read right
    assert sum(d["runs"] for d in costs["by_day"]) == 4
    assert Decimal(costs["total_usd"]) == Decimal("0.071300")  # the 2025 run is outside
    assert costs["runs"] == 4 and costs["timezone"] == "Europe/London"
    assert [a["name"] for a in costs["by_agent"]] == ["morning_brief", "orchestrator", "enrich"]
    assert {m["name"]: m["runs"] for m in costs["by_model"]} == {
        "claude-opus-5-5": 3,
        "claude-haiku-5-5": 1,
    }
    assert (await client.get("/runs")).status_code == 401


async def test_costs_are_bucketed_by_london_day(
    client: AsyncClient, session: AsyncSession, user: User
) -> None:
    # 23:30 UTC on 30 June is 00:30 on 1 July in London (BST).
    session.add(run_row(user, "orchestrator", "2026-06-30T23:30:00+00:00", "0.010000"))
    await session.flush()
    costs = (await client.get("/runs/costs?days=365", headers=AUTH)).json()
    runs_on = {d["day"]: d["runs"] for d in costs["by_day"]}
    assert runs_on["2026-07-01"] == 1 and runs_on["2026-06-30"] == 0
