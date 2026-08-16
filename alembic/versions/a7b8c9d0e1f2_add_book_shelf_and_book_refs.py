"""Add book_shelf_id to lp_books and book_id to lp_book_chapter.

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-08-15

Changes
-------
- Add ``book_shelf_id`` column to ``lp_books`` (nullable, indexed).
- Add ``book_id`` column to ``lp_book_chapter`` (nullable, indexed).

No foreign key constraints at this point. Additive only: new columns,
no drops.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: str | None = "f6a7b8c9d0e1"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "lp_books",
        sa.Column("book_shelf_id", sa.Uuid(), nullable=True),
    )
    op.create_index("ix_lp_books_book_shelf_id", "lp_books", ["book_shelf_id"], unique=False)
    op.add_column(
        "lp_book_chapter",
        sa.Column("book_id", sa.Uuid(), nullable=True),
    )
    op.create_index("ix_lp_book_chapter_book_id", "lp_book_chapter", ["book_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_lp_book_chapter_book_id", table_name="lp_book_chapter")
    op.drop_column("lp_book_chapter", "book_id")
    op.drop_index("ix_lp_books_book_shelf_id", table_name="lp_books")
    op.drop_column("lp_books", "book_shelf_id")
