"""Conversations, agent run logs, approvals and the audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from brainos.db.base import (
    Base,
    CreatedAtMixin,
    IdMixin,
    TimestampMixin,
    UserOwnedMixin,
    str_enum,
)
from brainos.db.enums import (
    ActionOutcome,
    ApprovalStatus,
    Channel,
    MessageRole,
    RiskLevel,
    RunStatus,
    StepKind,
)


class Conversation(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    __tablename__ = "conversations"

    channel: Mapped[Channel] = mapped_column(
        str_enum(Channel, "conversation_channel"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(Text)


class ConversationMessage(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """One API message, stored exactly as sent/received (content blocks as JSON).

    Append-only: thinking blocks must be replayed unchanged, so history is never edited.
    """

    __tablename__ = "conversation_messages"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[MessageRole] = mapped_column(str_enum(MessageRole, "message_role"), nullable=False)
    content: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL")
    )

    __table_args__ = (UniqueConstraint("conversation_id", "ordinal"),)


class AgentRun(IdMixin, UserOwnedMixin, Base):
    """One agent invocation, with totals. Per-call detail lives in agent_steps."""

    __tablename__ = "agent_runs"

    agent: Mapped[str] = mapped_column(String(64), nullable=False)  # orchestrator, organiser...
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    channel: Mapped[Channel] = mapped_column(str_enum(Channel, "run_channel"), nullable=False)
    status: Mapped[RunStatus] = mapped_column(
        str_enum(RunStatus, "run_status"), nullable=False, server_default=RunStatus.RUNNING.value
    )
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_agent_runs_user_started", "user_id", "started_at"),)


class AgentStep(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """One model call or tool call inside a run. Inputs/outputs are redacted and truncated."""

    __tablename__ = "agent_steps"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[StepKind] = mapped_column(str_enum(StepKind, "step_kind"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)  # model id or tool name
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (UniqueConstraint("run_id", "ordinal"),)


class Approval(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """An external action waiting for my decision. Nothing external runs without one."""

    __tablename__ = "approvals"

    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), index=True
    )
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(
        str_enum(RiskLevel, "approval_risk_level"), nullable=False
    )
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Human-readable description of exactly what will happen if approved.
    preview: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ApprovalStatus] = mapped_column(
        str_enum(ApprovalStatus, "approval_status"),
        nullable=False,
        server_default=ApprovalStatus.PENDING.value,
    )
    decided_via: Mapped[Channel | None] = mapped_column(str_enum(Channel, "approval_channel"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the Telegram bot announced it (so it is announced once).
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "ix_approvals_pending",
            "user_id",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )


class ActionAudit(IdMixin, UserOwnedMixin, Base):
    """Every tool action that changed something outside BrainOS. Append-only."""

    __tablename__ = "actions_audit"

    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approvals.id", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL")
    )
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str | None] = mapped_column(Text)  # e.g. gmail draft id, issue URL
    arguments_redacted: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    outcome: Mapped[ActionOutcome] = mapped_column(
        str_enum(ActionOutcome, "action_outcome"), nullable=False
    )
    result_summary: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
