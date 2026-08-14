"""Add document_process_id to lp_book_process and lp_agent_process.

Revision ID: a1b2c3d4e5f6
Revises: 998e3448c336
Create Date: 2026-08-14

Changes
-------
Add ``document_process_id`` (nullable UUID, indexed) to
``lp_book_process`` and ``lp_agent_process``. This provides a direct
linkage from Pipeline 2/3 jobs to the originating
``lp_document_process`` row, replacing the fragile
``lp_documents.source == lp_document_process.abs_path`` reverse-join
in ``BookProcessPoller``.

Additive only: new columns are nullable with no backfill required.
Existing rows keep NULL and fall back to the legacy join.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "998e3448c336"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    for table in ("lp_book_process", "lp_agent_process"):
        op.add_column(
            table,
            sa.Column("document_process_id", sa.Uuid(), nullable=True),
        )
        op.create_index(
            f"ix_{table}_document_process_id",
            table,
            ["document_process_id"],
        )


def downgrade() -> None:
    for table in ("lp_agent_process", "lp_book_process"):
        op.drop_index(f"ix_{table}_document_process_id", table_name=table)
        op.drop_column(table, "document_process_id")
