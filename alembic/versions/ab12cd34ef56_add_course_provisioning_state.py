"""Add durable course mirror provisioning state.

Revision ID: ab12cd34ef56
Revises: e8f9721937fd
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision: str = "ab12cd34ef56"
down_revision: str | None = "e8f9721937fd"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "courses",
        sa.Column("provisioning_status", sa.String(), nullable=False, server_default="ready"),
    )
    op.add_column("courses", sa.Column("provisioning_error", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("courses", "provisioning_error")
    op.drop_column("courses", "provisioning_status")
