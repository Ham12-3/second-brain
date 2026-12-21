"""Users, sources and raw captured items."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from brainos.db.base import Base, IdMixin, TimestampMixin, UserOwnedMixin, str_enum
from brainos.db.enums import ItemStatus, SourceKind


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default="Europe/London"
    )


class Source(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """Where something came from: a file path, a URL, a Telegram message, an email."""

    __tablename__ = "sources"

    kind: Mapped[SourceKind] = mapped_column(str_enum(SourceKind, "source_kind"), nullable=False)
    # Stable external reference: vault-relative path, URL, telegram message id, email id.
    external_ref: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default="{}"
    )

    __table_args__ = (Index("ix_sources_user_kind_ref", "user_id", "kind", "external_ref"),)


class Item(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """Raw captured content, before the write path turns it into notes."""

    __tablename__ = "items"

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sources.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[ItemStatus] = mapped_column(
        str_enum(ItemStatus, "item_status"), nullable=False, server_default=ItemStatus.INBOX.value
    )
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_text: Mapped[str | None] = mapped_column(Text)
    # Binary payloads (PDF, audio) live in object storage; this is the key/path.
    blob_path: Mapped[str | None] = mapped_column(Text)
    # sha256 of the normalised content: makes capture idempotent (re-importing is a no-op).
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("user_id", "content_hash"),
        Index("ix_items_user_status", "user_id", "status"),
    )
