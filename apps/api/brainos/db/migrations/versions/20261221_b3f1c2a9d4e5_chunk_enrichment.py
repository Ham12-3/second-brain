"""Chunk enrichment: Claude-written context and search terms, indexed at weight C.

Revision ID: b3f1c2a9d4e5
Revises: e7c08d30dbe4
Create Date: 2026-12-21 15:00:00+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b3f1c2a9d4e5"
down_revision: str | Sequence[str] | None = "e7c08d30dbe4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TSV = (
    "setweight(to_tsvector('english'::regconfig, coalesce(context, '')), 'A') || "
    "setweight(to_tsvector('english'::regconfig, content), 'B')"
)
NEW_TSV = (
    OLD_TSV + " || setweight(to_tsvector('english'::regconfig, coalesce(enrichment, '')), 'C')"
)


def _replace_tsv(expression: str) -> None:
    # A generated column's expression can't be altered in place: drop and re-add it.
    op.drop_index("ix_chunks_tsv", table_name="chunks", postgresql_using="gin")
    op.drop_column("chunks", "tsv")
    op.add_column(
        "chunks",
        sa.Column(
            "tsv", postgresql.TSVECTOR(), sa.Computed(expression, persisted=True), nullable=False
        ),
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], unique=False, postgresql_using="gin")


def upgrade() -> None:
    op.add_column("chunks", sa.Column("enrichment", sa.Text(), server_default="", nullable=False))
    _replace_tsv(NEW_TSV)


def downgrade() -> None:
    _replace_tsv(OLD_TSV)
    op.drop_column("chunks", "enrichment")
