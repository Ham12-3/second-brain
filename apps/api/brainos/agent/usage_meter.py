"""Cost tracking for model calls made outside the agent loop (summaries, enrichment, the
organiser, reading links and PDFs).

Those calls happen deep inside the write path, which has no session to log to. Each one
reports its usage here; the entry point that does have a session and user (processing an
item, organising a note, re-indexing an edit) wraps the work in `metering()` and saves one
`agent_runs` row per kind of call with `save()`. Outside `metering()` nothing is recorded.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from brainos.agent.model import Usage
from brainos.agent.pricing import cost_usd
from brainos.db.enums import Channel, RunStatus
from brainos.db.models import AgentRun
from brainos.logs import redact


@dataclass(frozen=True)
class MeteredCall:
    agent: str  # summarise, enrich, organise, fetch_url, read_pdf
    model: str
    prompt_version: str
    usage: Usage
    latency_ms: int


_calls: ContextVar[list[MeteredCall] | None] = ContextVar("brainos_metered_calls", default=None)


def record(agent: str, response: Any, started: float, prompt_version: str = "") -> None:
    """Note one API response's usage, if a `metering()` block is active."""
    calls = _calls.get()
    usage = getattr(response, "usage", None)
    if calls is None or usage is None:
        return
    calls.append(
        MeteredCall(
            agent=agent,
            model=str(getattr(response, "model", "unknown")),
            prompt_version=prompt_version or agent,
            usage=Usage(
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
                cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
            ),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    )


@contextmanager
def metering() -> Iterator[list[MeteredCall]]:
    """Collect the calls made inside this block (including in tasks it starts)."""
    calls: list[MeteredCall] = []
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def save(
    session: AsyncSession,
    user_id: uuid.UUID,
    calls: list[MeteredCall],
    *,
    label: str,
    error: str | None = None,
) -> None:
    """Add one run row per (agent, model). The caller commits."""
    grouped: dict[tuple[str, str], list[MeteredCall]] = {}
    for call in calls:
        grouped.setdefault((call.agent, call.model), []).append(call)
    now = datetime.now(UTC)
    for (agent, model), group in grouped.items():
        usage = sum((c.usage for c in group), Usage())
        latency = sum(c.latency_ms for c in group)
        session.add(
            AgentRun(
                user_id=user_id,
                agent=agent,
                channel=Channel.JOB,
                status=RunStatus.FAILED if error else RunStatus.SUCCEEDED,
                model=model,
                prompt_version=group[0].prompt_version[:64],
                input=redact(label)[:4000],
                output=f"{len(group)} call(s)",
                error=redact(error)[:2000] if error else None,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
                cost_usd=cost_usd(model, usage) or Decimal(0),
                latency_ms=latency,
                finished_at=now,
            )
        )
