"""Approvals (pending external actions) and the action audit log."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select, update

from brainos.actions import ApprovalError, approve_and_run, reject
from brainos.api.auth import CurrentUser
from brainos.db.enums import ActionOutcome, ApprovalStatus, Channel, RiskLevel
from brainos.db.models import ActionAudit, Approval

router = APIRouter(tags=["approvals"])


class AuditOut(BaseModel):
    id: uuid.UUID
    approval_id: uuid.UUID | None
    tool_name: str
    outcome: ActionOutcome
    result_summary: str | None
    error: str | None
    arguments: dict[str, Any]
    executed_at: datetime


class ApprovalOut(BaseModel):
    id: uuid.UUID
    tool_name: str
    risk_level: RiskLevel
    preview: str
    arguments: dict[str, Any]
    status: ApprovalStatus
    run_id: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None
    decided_at: datetime | None
    decided_via: Channel | None
    notified_at: datetime | None
    audit: AuditOut | None = None


class DecisionIn(BaseModel):
    via: Literal["web", "telegram"] = "web"


def _audit_out(a: ActionAudit) -> AuditOut:
    return AuditOut(
        id=a.id,
        approval_id=a.approval_id,
        tool_name=a.tool_name,
        outcome=a.outcome,
        result_summary=a.result_summary,
        error=a.error,
        arguments=a.arguments_redacted,
        executed_at=a.executed_at,
    )


def _out(a: Approval, audit: ActionAudit | None = None) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        tool_name=a.tool_name,
        risk_level=a.risk_level,
        preview=a.preview,
        arguments=a.arguments,
        status=a.status,
        run_id=a.run_id,
        created_at=a.created_at,
        expires_at=a.expires_at,
        decided_at=a.decided_at,
        decided_via=a.decided_via,
        notified_at=a.notified_at,
        audit=_audit_out(audit) if audit else None,
    )


@router.get("/approvals", response_model=list[ApprovalOut])
async def list_approvals(
    request: Request,
    user: CurrentUser,
    status_filter: Annotated[Literal["pending", "all"], Query(alias="status")] = "pending",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalOut]:
    async with request.app.state.db.sessionmaker() as session:
        # Expire stale requests so they can't be approved later by accident.
        await session.execute(
            update(Approval)
            .where(
                Approval.user_id == user.id,
                Approval.status == ApprovalStatus.PENDING,
                Approval.expires_at < datetime.now(UTC),
            )
            .values(status=ApprovalStatus.EXPIRED)
        )
        await session.commit()
        query = select(Approval).where(Approval.user_id == user.id)
        if status_filter == "pending":
            query = query.where(Approval.status == ApprovalStatus.PENDING)
        approvals = (
            await session.scalars(query.order_by(Approval.created_at.desc()).limit(limit))
        ).all()
        audits = {
            a.approval_id: a
            for a in await session.scalars(
                select(ActionAudit).where(ActionAudit.approval_id.in_([x.id for x in approvals]))
            )
        }
        return [_out(a, audits.get(a.id)) for a in approvals]


def _http(exc: ApprovalError) -> HTTPException:
    code = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "not_pending": status.HTTP_409_CONFLICT,
        "tool_unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(code, exc.message)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID, body: DecisionIn, request: Request, user: CurrentUser
) -> ApprovalOut:
    """Approve and run the action now; the response includes the audit record."""
    async with request.app.state.db.sessionmaker() as session:
        try:
            approval, audit = await approve_and_run(
                session,
                user.id,
                approval_id,
                Channel(body.via),
                lookup=request.app.state.tool_source.get,
                settings=request.app.state.settings,
            )
        except ApprovalError as exc:
            raise _http(exc) from exc
        return _out(approval, audit)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
async def reject_route(
    approval_id: uuid.UUID, body: DecisionIn, request: Request, user: CurrentUser
) -> ApprovalOut:
    async with request.app.state.db.sessionmaker() as session:
        try:
            approval = await reject(session, user.id, approval_id, Channel(body.via))
        except ApprovalError as exc:
            raise _http(exc) from exc
        return _out(approval)


@router.post("/approvals/{approval_id}/notified", response_model=ApprovalOut)
async def mark_notified(approval_id: uuid.UUID, request: Request, user: CurrentUser) -> ApprovalOut:
    async with request.app.state.db.sessionmaker() as session:
        approval = await session.scalar(
            select(Approval).where(Approval.id == approval_id, Approval.user_id == user.id)
        )
        if approval is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval not found.")
        approval.notified_at = approval.notified_at or datetime.now(UTC)
        await session.commit()
        return _out(approval)


@router.get("/audit", response_model=list[AuditOut])
async def audit_log(
    request: Request, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[AuditOut]:
    async with request.app.state.db.sessionmaker() as session:
        rows = await session.scalars(
            select(ActionAudit)
            .where(ActionAudit.user_id == user.id)
            .order_by(ActionAudit.executed_at.desc())
            .limit(limit)
        )
        return [_audit_out(a) for a in rows]
