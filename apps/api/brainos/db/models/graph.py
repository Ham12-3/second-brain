"""Semantic and episodic memory: entities, facts, the knowledge graph, and episodes."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from brainos.db.base import (
    Base,
    CreatedAtMixin,
    IdMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UserOwnedMixin,
    str_enum,
)
from brainos.db.enums import EntityType, EpisodeKind


class Entity(IdMixin, UserOwnedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A person, project, organisation, topic, area or place."""

    __tablename__ = "entities"

    type: Mapped[EntityType] = mapped_column(str_enum(EntityType, "entity_type"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    description: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # Matching on name and aliases happens before creating a new entity.
        Index(
            "uq_entities_user_type_lower_name",
            "user_id",
            "type",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_entities_aliases", "aliases", postgresql_using="gin"),
    )


class Fact(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """A dated claim about an entity: (subject, predicate, value).

    Conflicting facts are both kept. The newer one is marked current and the older one
    points at it through `superseded_by_id`. Nothing is silently deleted.
    """

    __tablename__ = "facts"

    subject_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    predicate: Mapped[str] = mapped_column(String(128), nullable=False)
    object_text: Mapped[str] = mapped_column(Text, nullable=False)
    object_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="SET NULL")
    )
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("facts.id", ondelete="SET NULL")
    )
    source_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL")
    )
    confidence: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (
        Index(
            "ix_facts_current_subject_predicate",
            "subject_entity_id",
            "predicate",
            postgresql_where=text("is_current"),
        ),
    )


class NoteEntity(UserOwnedMixin, CreatedAtMixin, Base):
    """Edge: a note mentions / is about an entity."""

    __tablename__ = "note_entities"

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("entities.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    relation: Mapped[str] = mapped_column(String(64), primary_key=True, server_default="mentions")


class EntityLink(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """Edge between two entities, e.g. person -works_on-> project."""

    __tablename__ = "entity_links"

    from_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    to_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relation: Mapped[str] = mapped_column(String(64), nullable=False)
    source_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL")
    )

    __table_args__ = (UniqueConstraint("from_entity_id", "to_entity_id", "relation"),)


class Episode(IdMixin, UserOwnedMixin, TimestampMixin, Base):
    """Something that happened at a point in time: a meeting, decision, conversation."""

    __tablename__ = "episodes"

    kind: Mapped[EpisodeKind] = mapped_column(str_enum(EpisodeKind, "episode_kind"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("ix_episodes_user_occurred", "user_id", "occurred_at"),)


class EpisodeEntity(UserOwnedMixin, Base):
    __tablename__ = "episode_entities"

    episode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("episodes.id", ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("entities.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(64), nullable=False, server_default="participant")
