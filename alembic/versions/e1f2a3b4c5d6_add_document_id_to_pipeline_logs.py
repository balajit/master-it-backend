"""Add document_id FK to lp_pipeline_logs with deterministic backfill.

Wave 2 — first cross-table FK.

Revision ID: e1f2a3b4c5d6
Revises: d5e6f7a8b9c0
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d5e6f7a8b9c0"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("lp_pipeline_logs", sa.Column("document_id", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_lp_pipeline_logs_document_id",
        "lp_pipeline_logs",
        ["document_id"],
        postgresql_where=sa.text("document_id IS NOT NULL"),
        sqlite_where=sa.text("document_id IS NOT NULL"),
    )
    op.create_index(
        "ix_lp_pipeline_logs_document_id_stage",
        "lp_pipeline_logs",
        ["document_id", "stage"],
        postgresql_where=sa.text("document_id IS NOT NULL"),
        sqlite_where=sa.text("document_id IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_lp_pipeline_logs_document_id",
        "lp_pipeline_logs",
        "lp_documents",
        ["document_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # Pass 1: via lp_document_process.abs_path -> lp_documents.source (preferred)
    op.execute(sa.text("""
        UPDATE lp_pipeline_logs
        SET document_id = (
            SELECT d.id FROM lp_documents d
            WHERE d.source = (
                SELECT p.abs_path FROM lp_document_process p
                WHERE p.id = lp_pipeline_logs.document_process_id
            )
            ORDER BY d.created_at DESC LIMIT 1
        )
        WHERE document_id IS NULL AND document_process_id IS NOT NULL
    """))
    # Pass 2: legacy where process row gone but basename still matches (LIKE suffix)
    op.execute(sa.text("""
        UPDATE lp_pipeline_logs
        SET document_id = (
            SELECT d.id FROM lp_documents d
            WHERE d.source LIKE '%' || lp_pipeline_logs.source
            ORDER BY d.created_at DESC LIMIT 1
        )
        WHERE document_id IS NULL
          AND source IS NOT NULL AND source != ''
    """))


def downgrade() -> None:
    op.drop_constraint("fk_lp_pipeline_logs_document_id", "lp_pipeline_logs", type_="foreignkey")
    op.drop_index("ix_lp_pipeline_logs_document_id_stage", table_name="lp_pipeline_logs")
    op.drop_index("ix_lp_pipeline_logs_document_id", table_name="lp_pipeline_logs")
    op.drop_column("lp_pipeline_logs", "document_id")
