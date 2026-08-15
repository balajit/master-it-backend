"""Add FK from lp_book_shelf.course_id to lp_courses.id.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-08-14

Changes
-------
Add foreign key constraint from ``lp_book_shelf.course_id`` to
``lp_courses.id`` with ON DELETE CASCADE and an index on course_id.
LP courses is the parent table for book shelves.

Additive only: adds constraint and index.
"""

from __future__ import annotations

from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | None = "e5f6a7b8c9d0"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Create index first (if not exists) for FK column
    op.execute("CREATE INDEX IF NOT EXISTS ix_lp_book_shelf_course_id ON lp_book_shelf (course_id)")
    # Add FK constraint
    op.create_foreign_key(
        "fk_lp_book_shelf_course_id_lp_courses",
        "lp_book_shelf",
        "lp_courses",
        ["course_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_lp_book_shelf_course_id_lp_courses",
        "lp_book_shelf",
        type_="foreignkey",
    )
    op.execute("DROP INDEX IF EXISTS ix_lp_book_shelf_course_id")
