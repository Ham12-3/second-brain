"""Commitments, tasks and procedural memory (preferences)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from brainos.db.base import Base, IdMixin, TimestampMixin, UserOwnedMixin, str_enum
from brainos.db.enums import (
    CommitmentDirection,
    CommitmentStatus,
    PreferenceSource,
    ReminderState,
    TaskStatus,
)


class Commitment(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """Something I promised someone, or someone promised me."""

    __tablename__ = "commitments"

    direction: Mapped[CommitmentDirection] = mapped_column(
        str_enum(CommitmentDirection, "commitment_direction"), nullable=False
    )
    counterparty_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="SET NULL")
    )
    # Kept even when the person is linked, so the commitment reads well on its own.
    counterparty_name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[CommitmentStatus] = mapped_column(
        str_enum(CommitmentStatus, "commitment_status"),
        nullable=False,
        server_default=CommitmentStatus.OPEN.value,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL")
    )
    # The commitment tracker (and morning brief) tell each escalation once: due soon, overdue.
    reminder_state: Mapped[ReminderState | None] = mapped_column(
        str_enum(ReminderState, "reminder_state")
    )
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "ix_commitments_open_due",
            "user_id",
            "due_at",
            postgresql_where=text("status = 'open'"),
        ),
    )


class Task(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    __tablename__ = "tasks"

    title: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TaskStatus] = mapped_column(
        str_enum(TaskStatus, "task_status"), nullable=False, server_default=TaskStatus.TODO.value
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    priority: Mapped[int | None] = mapped_column(Integer)
    note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL"), index=True
    )
    project_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="SET NULL"), index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_tasks_user_status_due", "user_id", "status", "due_at"),)


class Preference(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """Procedural memory: how I like things done. Superseded, never deleted."""

    __tablename__ = "preferences"

    category: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g. "writing", "meetings"
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[PreferenceSource] = mapped_column(
        str_enum(PreferenceSource, "preference_source"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("preferences.id", ondelete="SET NULL")
    )
    source_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL")
    )
