"""Add FK from lp_book_chapter.book_id to lp_books.id.

Revision ID: b2c3d4e5f6a7
Revises: a7b8c9d0e1f2
Create Date: 2026-08-15

Changes
-------
Add foreign key constraint from ``lp_book_chapter.book_id`` to
``lp_books.id`` with ON DELETE CASCADE. The index on book_id already
exists from the previous migration.

Additive only: adds constraint.
"""

from __future__ import annotations

from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "a7b8c9d0e1f2"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_lp_book_chapter_book_id_lp_books",
        "lp_book_chapter",
        "lp_books",
        ["book_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_lp_book_chapter_book_id_lp_books",
        "lp_book_chapter",
        type_="foreignkey",
    )
