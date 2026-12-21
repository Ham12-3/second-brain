"""Deciding approvals and running approved external actions (ADR 0009).

Order of operations on approve, so an action can never run twice:
1. lock the approval; it must be `pending` and not expired
2. mark it `approved` and COMMIT (a crash after this leaves it approved-not-run, never pending)
3. run the tool, write an `actions_audit` row, mark `executed` or `failed`, commit
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.config import Settings
from brainos.db.enums import ActionOutcome, ApprovalStatus, Channel
from brainos.db.models import ActionAudit, Approval
from brainos.logs import redact
from brainos.tools.base import Tool, ToolContext

ToolLookup = Callable[[str], Awaitable[Tool | None]]
MAX_ARG_CHARS = 300  # audit logs keep a preview of long values (e.g. email bodies), not all
MAX_RESULT_CHARS = 1000


class ApprovalError(Exception):
    """A decision that can't be made; `message` is safe to show the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def audit_arguments(args: Any) -> Any:
    if isinstance(args, str):
        text = redact(args)
        return text if len(text) <= MAX_ARG_CHARS else text[:MAX_ARG_CHARS] + "… [truncated]"
    if isinstance(args, dict):
        return {k: audit_arguments(v) for k, v in args.items()}
    if isinstance(args, list):
        return [audit_arguments(v) for v in args]
    return args


async def _load_for_decision(
    session: AsyncSession, user_id: uuid.UUID, approval_id: uuid.UUID
) -> Approval:
    approval = await session.scalar(
        select(Approval)
        .where(Approval.id == approval_id, Approval.user_id == user_id)
        .with_for_update()
    )
    if approval is None:
        raise ApprovalError("not_found", "Approval not found.")
    now = datetime.now(UTC)
    if (
        approval.status is ApprovalStatus.PENDING
        and approval.expires_at
        and approval.expires_at < now
    ):
        approval.status = ApprovalStatus.EXPIRED
        await session.commit()
    if approval.status is not ApprovalStatus.PENDING:
        raise ApprovalError("not_pending", f"This request is already {approval.status.value}.")
    return approval


async def reject(
    session: AsyncSession, user_id: uuid.UUID, approval_id: uuid.UUID, via: Channel
) -> Approval:
    approval = await _load_for_decision(session, user_id, approval_id)
    approval.status = ApprovalStatus.REJECTED
    approval.decided_at = datetime.now(UTC)
    approval.decided_via = via
    await session.commit()
    return approval


async def approve_and_run(
    session: AsyncSession,
    user_id: uuid.UUID,
    approval_id: uuid.UUID,
    via: Channel,
    *,
    lookup: ToolLookup,
    settings: Settings,
) -> tuple[Approval, ActionAudit]:
    approval = await _load_for_decision(session, user_id, approval_id)
    tool = await lookup(approval.tool_name)
    if tool is None:
        raise ApprovalError(
            "tool_unavailable",
            f"{approval.tool_name} isn't available right now (is the service connected?). "
            "The request is still pending.",
        )
    approval.status = ApprovalStatus.APPROVED
    approval.decided_at = datetime.now(UTC)
    approval.decided_via = via
    await session.commit()  # from here on it can never be approved (and run) again

    ctx = ToolContext(
        session=session, user_id=user_id, settings=settings, embedder=None, run_id=approval.run_id
    )
    outcome, summary, error = ActionOutcome.SUCCESS, "", None
    try:
        output = await tool.handler(ctx, dict(approval.arguments))
        raw = (output.data or {}).get("raw")
        if isinstance(raw, str):
            summary = raw
        else:
            summary = (
                output.content if isinstance(output.content, str) else json.dumps(output.content)
            )
        if output.is_error:
            outcome, error = ActionOutcome.FAILURE, redact(summary)[:MAX_RESULT_CHARS]
    except Exception as exc:
        outcome, error = ActionOutcome.FAILURE, redact(f"{type(exc).__name__}: {exc}")[:2000]

    audit = ActionAudit(
        user_id=user_id,
        approval_id=approval.id,
        run_id=approval.run_id,
        tool_name=approval.tool_name,
        arguments_redacted=audit_arguments(approval.arguments),
        outcome=outcome,
        result_summary=redact(summary)[:MAX_RESULT_CHARS] or None,
        error=error,
    )
    session.add(audit)
    approval.status = (
        ApprovalStatus.EXECUTED if outcome is ActionOutcome.SUCCESS else ApprovalStatus.FAILED
    )
    await session.commit()
    return approval, audit
