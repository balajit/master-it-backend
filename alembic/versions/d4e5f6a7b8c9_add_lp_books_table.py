"""Add lp_books table for CanonicalBook top-level persistence.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-08-14

Changes
-------
Create ``lp_books`` table storing CanonicalBook metadata. Each row
corresponds to one CanonicalBook per document_id (unique). Chapters
remain in lp_book_chapter with FK to lp_documents; this table holds
the book-level id/title/metadata for direct CanonicalBook lookup.

Additive only: new table, no drops.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSON

revision: str = "d4e5f6a7b8c9"
down_revision: str | None = "c3d4e5f6a7b8"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "lp_books",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("metadata", JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["document_id"], ["lp_documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id"),
    )
    op.create_index("ix_lp_books_document_id", "lp_books", ["document_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_lp_books_document_id", table_name="lp_books")
    op.drop_table("lp_books")
