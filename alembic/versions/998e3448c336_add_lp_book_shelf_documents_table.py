"""Add lp_book_shelf_documents association table.

Revision ID: 998e3448c336
Revises: 15fc60025106
Create Date: 2026-08-13 22:33:31.152183

Changes
-------
Add ``lp_book_shelf_documents``, the many-to-many link table between
``lp_book_shelf`` and ``lp_documents`` (lp_ domain).  Composite primary key
(``shelf_id``, ``document_id``); both FKs cascade on delete.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "998e3448c336"
down_revision: str | None = "15fc60025106"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "lp_book_shelf_documents",
        sa.Column("shelf_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["shelf_id"],
            ["lp_book_shelf.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["lp_documents.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("shelf_id", "document_id"),
    )


def downgrade() -> None:
    op.drop_table("lp_book_shelf_documents")
