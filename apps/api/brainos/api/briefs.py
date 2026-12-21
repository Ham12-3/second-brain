"""Briefs: list them, mark them delivered (Telegram), and ask for one now."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from brainos.api.auth import CurrentUser
from brainos.db.enums import BriefKind, BriefStatus
from brainos.db.models import Brief
from brainos.proactive.schedule import DueRun, manual_run

router = APIRouter(tags=["briefs"])

EnqueueBrief = Callable[[uuid.UUID, DueRun], Awaitable[None]]

# Telegram only gets recent briefs: connecting the bot later shouldn't replay old ones.
DELIVERY_WINDOW = timedelta(hours=18)


class BriefOut(BaseModel):
    id: uuid.UUID
    kind: BriefKind
    period: str
    title: str
    status: BriefStatus
    body: str
    segments: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    error: str | None
    cost_usd: Decimal
    conversation_id: uuid.UUID | None
    scheduled_for: datetime | None
    created_at: datetime
    updated_at: datetime
    delivered_at: datetime | None


def _out(b: Brief) -> BriefOut:
    return BriefOut(
        id=b.id,
        kind=b.kind,
        period=b.period,
        title=b.title,
        status=b.status,
        body=b.body,
        segments=b.segments,
        sources=b.sources,
        error=b.error,
        cost_usd=b.cost_usd,
        conversation_id=b.conversation_id,
        scheduled_for=b.scheduled_for,
        created_at=b.created_at,
        updated_at=b.updated_at,
        delivered_at=b.delivered_at,
    )


@router.get("/briefs", response_model=list[BriefOut])
async def list_briefs(
    request: Request,
    user: CurrentUser,
    kind: BriefKind | None = None,
    undelivered: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[BriefOut]:
    query = select(Brief).where(Brief.user_id == user.id)
    if kind is not None:
        query = query.where(Brief.kind == kind)
    if undelivered:
        query = query.where(
            Brief.status == BriefStatus.READY,
            Brief.delivered_at.is_(None),
            Brief.updated_at > datetime.now(UTC) - DELIVERY_WINDOW,
        )
    async with request.app.state.db.sessionmaker() as session:
        rows = await session.scalars(query.order_by(Brief.updated_at.desc()).limit(limit))
        return [_out(b) for b in rows]


@router.post("/briefs/{brief_id}/delivered", status_code=status.HTTP_204_NO_CONTENT)
async def mark_delivered(brief_id: uuid.UUID, request: Request, user: CurrentUser) -> None:
    async with request.app.state.db.sessionmaker() as session:
        brief = await session.scalar(
            select(Brief).where(Brief.id == brief_id, Brief.user_id == user.id)
        )
        if brief is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "brief not found")
        brief.delivered_at = datetime.now(UTC)
        await session.commit()


class RunIn(BaseModel):
    kind: Literal["morning_brief", "weekly_review", "commitment_alert"]


@router.post("/briefs/run", status_code=status.HTTP_202_ACCEPTED)
async def run_now(body: RunIn, request: Request, user: CurrentUser) -> dict[str, str]:
    """Queue today's brief of this kind (remade if it exists). The worker writes it."""
    run = manual_run(BriefKind(body.kind), datetime.now(UTC), request.app.state.settings.timezone)
    enqueue: EnqueueBrief = request.app.state.enqueue_brief
    await enqueue(user.id, run)
    return {"status": "queued", "period": run.period}
