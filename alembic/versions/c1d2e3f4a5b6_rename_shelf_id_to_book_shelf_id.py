"""Rename lp_book_shelf_documents.shelf_id to book_shelf_id.

Revision ID: c1d2e3f4a5b6
Revises: b2c3d4e5f6a7
Create Date: 2026-08-15

Changes
-------
- Add ``book_shelf_id`` column to ``lp_book_shelf_documents`` (nullable).
- Backfill it from the existing ``shelf_id`` values.
- Recreate the composite primary key over ``(book_shelf_id, document_id)``
  and add the FK to ``lp_book_shelf.id`` (ON DELETE CASCADE), matching the
  ORM mapping.
- Drop the legacy ``shelf_id`` column.

Additive rename: new column, data copy, then drop of the legacy column.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "b2c3d4e5f6a7"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "lp_book_shelf_documents",
        sa.Column("book_shelf_id", sa.Uuid(), nullable=True),
    )
    op.execute(
        "UPDATE lp_book_shelf_documents SET book_shelf_id = shelf_id WHERE book_shelf_id IS NULL"
    )
    op.alter_column(
        "lp_book_shelf_documents",
        "book_shelf_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.create_foreign_key(
        "fk_lp_book_shelf_documents_book_shelf_id_lp_book_shelf",
        "lp_book_shelf_documents",
        "lp_book_shelf",
        ["book_shelf_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(
        "lp_book_shelf_documents_pkey",
        "lp_book_shelf_documents",
        type_="primary",
    )
    op.create_primary_key(
        "lp_book_shelf_documents_pkey",
        "lp_book_shelf_documents",
        ["book_shelf_id", "document_id"],
    )
    op.drop_column("lp_book_shelf_documents", "shelf_id")


def downgrade() -> None:
    op.add_column(
        "lp_book_shelf_documents",
        sa.Column("shelf_id", sa.Uuid(), nullable=True),
    )
    op.execute(
        "UPDATE lp_book_shelf_documents SET shelf_id = book_shelf_id WHERE shelf_id IS NULL"
    )
    op.alter_column(
        "lp_book_shelf_documents",
        "shelf_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.drop_constraint(
        "fk_lp_book_shelf_documents_book_shelf_id_lp_book_shelf",
        "lp_book_shelf_documents",
        type_="foreignkey",
    )
    op.drop_constraint(
        "lp_book_shelf_documents_pkey",
        "lp_book_shelf_documents",
        type_="primary",
    )
    op.create_primary_key(
        "lp_book_shelf_documents_pkey",
        "lp_book_shelf_documents",
        ["shelf_id", "document_id"],
    )
    op.drop_column("lp_book_shelf_documents", "book_shelf_id")
