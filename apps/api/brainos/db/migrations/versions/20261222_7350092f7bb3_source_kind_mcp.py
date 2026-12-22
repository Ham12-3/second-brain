"""source kind mcp

Revision ID: 7350092f7bb3
Revises: ef11f314b5e3
Create Date: 2026-12-22 05:45:35.272580+00:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7350092f7bb3"
down_revision: str | Sequence[str] | None = "ef11f314b5e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Autogenerate doesn't compare CHECK constraints: swap it by hand (ADR 0005).
OLD = ("manual", "telegram", "url", "pdf", "email", "voice", "vault_import", "agent")
NEW = (*OLD, "mcp")


def _check(values: tuple[str, ...]) -> str:
    return "kind IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    """Allow sources of kind 'mcp' (notes saved from Claude via the BrainOS MCP server)."""
    op.drop_constraint(op.f("ck_sources_source_kind"), "sources", type_="check")
    op.create_check_constraint("source_kind", "sources", _check(NEW))


def downgrade() -> None:
    op.drop_constraint(op.f("ck_sources_source_kind"), "sources", type_="check")
    op.create_check_constraint("source_kind", "sources", _check(OLD))
