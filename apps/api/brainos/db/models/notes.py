"""Notes, their revision history, note-to-note links, and searchable chunks."""

from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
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
from brainos.db.enums import EditedBy, ParaBucket

# Size of the embedding column. Changing the embedding model to one with a different
# size needs a migration plus a re-embed job; the app refuses to start on a mismatch.
EMBEDDING_DIMENSIONS = 1536

# Weighted search document: A = title/heading trail, B = chunk text, C = enrichment.
TSV_EXPRESSION = (
    "setweight(to_tsvector('english'::regconfig, coalesce(context, '')), 'A') || "
    "setweight(to_tsvector('english'::regconfig, content), 'B') || "
    "setweight(to_tsvector('english'::regconfig, coalesce(enrichment, '')), 'C')"
)


class Note(IdMixin, UserOwnedMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "notes"

    item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("items.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)  # markdown
    summary: Mapped[str | None] = mapped_column(Text)
    # NULL until the organiser has classified the note (Phase 3).
    para_bucket: Mapped[ParaBucket | None] = mapped_column(str_enum(ParaBucket, "para_bucket"))
    # The project/area the note belongs to. Free text now; linked to an entity in Phase 3.
    para_ref: Mapped[str | None] = mapped_column(Text)
    para_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id", ondelete="SET NULL")
    )
    # Stable key for imported files (vault-relative path). Survives DB rebuilds, so evals
    # and the markdown export use it instead of the UUID.
    source_path: Mapped[str | None] = mapped_column(Text)
    # When the content happened / was written (frontmatter date), as opposed to created_at.
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    # Set when the user chose the PARA bucket by hand; the organiser then leaves it alone.
    para_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    organised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    organiser_version: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        Index(
            "uq_notes_user_source_path",
            "user_id",
            "source_path",
            unique=True,
            postgresql_where=text("source_path IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index("ix_notes_user_para", "user_id", "para_bucket"),
    )


class NoteRevision(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """Snapshot of a note before each change. Edits never lose history."""

    __tablename__ = "note_revisions"

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    para_bucket: Mapped[ParaBucket | None] = mapped_column(
        str_enum(ParaBucket, "revision_para_bucket")
    )
    edited_by: Mapped[EditedBy] = mapped_column(str_enum(EditedBy, "edited_by"), nullable=False)

    __table_args__ = (UniqueConstraint("note_id", "revision"),)


class NoteLink(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """A link from one note to another, e.g. an Obsidian [[wikilink]].

    `to_note_id` is NULL while the target doesn't exist yet; `target_text` keeps the
    original link text so it can be resolved later.
    """

    __tablename__ = "note_links"

    from_note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    to_note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), index=True
    )
    target_text: Mapped[str] = mapped_column(Text, nullable=False)
    relation: Mapped[str] = mapped_column(String(64), nullable=False, server_default="links_to")

    __table_args__ = (UniqueConstraint("from_note_id", "target_text", "relation"),)


class Chunk(IdMixin, UserOwnedMixin, CreatedAtMixin, Base):
    """A searchable slice of a note: embedded for vector search, indexed for keyword search."""

    __tablename__ = "chunks"

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    # Note title + heading trail, e.g. "Project Atlas > Decisions". Weighted higher in FTS
    # and prepended to the text that is embedded.
    context: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    # Claude-written context line + likely search terms (contextual retrieval, ADR 0006).
    # Indexed for keyword search only; never shown to the model as note content.
    enrichment: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))

    __table_args__ = (
        UniqueConstraint("note_id", "ordinal"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )
