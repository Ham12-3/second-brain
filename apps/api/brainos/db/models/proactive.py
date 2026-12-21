"""Briefs: the morning brief, weekly review and commitment alerts (Phase 5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from brainos.db.base import Base, IdMixin, TimestampMixin, UserOwnedMixin, str_enum
from brainos.db.enums import BriefKind, BriefStatus


class Brief(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """One generated brief. `period` (the local date it is for) makes generation idempotent."""

    __tablename__ = "briefs"

    kind: Mapped[BriefKind] = mapped_column(str_enum(BriefKind, "brief_kind"), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[BriefStatus] = mapped_column(
        str_enum(BriefStatus, "brief_status"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    # Same shapes as a chat answer, so the web app renders citations the same way.
    segments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=0)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("user_id", "kind", "period", name="uq_briefs_period"),)
