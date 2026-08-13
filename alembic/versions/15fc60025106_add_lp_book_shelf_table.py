"""Add lp_book_shelf table.

Revision ID: 15fc60025106
Revises: f7e8d9c0b1a2
Create Date: 2026-08-13 14:57:34.673840

Changes
-------
Add ``lp_book_shelf`` (lp_ domain).  ``course_id`` is a plain UUID column with no
foreign key — lp_* tables never reference non-lp_* tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "15fc60025106"
down_revision: str | None = "f7e8d9c0b1a2"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "lp_book_shelf",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("lp_book_shelf")
