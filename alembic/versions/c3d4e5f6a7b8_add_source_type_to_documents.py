"""Add source_type discriminator to documents tables.

Revision ID: c3d4e5f6a7b8
Revises: a1b2c3d4e5f6
Create Date: 2026-08-14

Changes
-------
Add nullable ``source_type`` (VARCHAR(16)) to:
- ``documents``          (main DB, src/database/models.py)
- ``lp_documents``       (LP canonical docs)
- ``lp_document_process`` (LP queue)

Additive only: columns are nullable with no backfill required.
Existing rows keep NULL (treated as file). New rows set
``source_type='file'`` or ``'url'`` explicitly. No drops.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("source_type", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "lp_documents",
        sa.Column("source_type", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "lp_document_process",
        sa.Column("source_type", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("lp_document_process", "source_type")
    op.drop_column("lp_documents", "source_type")
    op.drop_column("documents", "source_type")
