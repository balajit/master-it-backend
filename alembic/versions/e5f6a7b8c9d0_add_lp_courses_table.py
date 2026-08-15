"""Add lp_courses table for LP domain courses.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-08-14

Changes
-------
Create ``lp_courses`` table mirroring main ``courses`` in the LP domain.
Primary key is UUID (deterministic from integer course_id via
course_id_to_uuid). Hooked up with courses router in learning_platform.

Additive only: new table, no drops.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | None = "d4e5f6a7b8c9"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "lp_courses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("description", sa.String(), nullable=False, server_default=""),
        sa.Column("number_of_credits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("difficulty", sa.String(length=32), nullable=False, server_default="beginner"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="COMING_SOON"),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_lp_courses_title", "lp_courses", ["title"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_lp_courses_title", table_name="lp_courses")
    op.drop_table("lp_courses")
