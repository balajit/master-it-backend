"""Add source_full, source_type, stage_output_json, elapsed_ms to lp_pipeline_logs.

Wave 1 — leaf columns, no FK, fully additive.

Revision ID: d5e6f7a8b9c0
Revises: c1d2e3f4a5b6
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from learning_platform.infrastructure.persistence.models.base import JsonType

revision: str = "d5e6f7a8b9c0"
down_revision: str | None = "c1d2e3f4a5b6"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("lp_pipeline_logs", sa.Column("source_full", sa.Text(), nullable=True))
    op.add_column("lp_pipeline_logs", sa.Column("source_type", sa.String(length=16), nullable=True))
    op.add_column("lp_pipeline_logs", sa.Column("stage_output_json", JsonType, nullable=True))
    op.add_column("lp_pipeline_logs", sa.Column("elapsed_ms", sa.Integer(), nullable=True))
    # Backfill source_full/source_type from parent process (SQLite + Postgres compatible)
    op.execute(sa.text("""
        UPDATE lp_pipeline_logs
        SET source_full = (
            SELECT p.abs_path FROM lp_document_process p
            WHERE p.id = lp_pipeline_logs.document_process_id
        )
        WHERE source_full IS NULL AND document_process_id IS NOT NULL
    """))
    op.execute(sa.text("""
        UPDATE lp_pipeline_logs
        SET source_type = (
            SELECT p.source_type FROM lp_document_process p
            WHERE p.id = lp_pipeline_logs.document_process_id
        )
        WHERE source_type IS NULL AND document_process_id IS NOT NULL
    """))


def downgrade() -> None:
    op.drop_column("lp_pipeline_logs", "elapsed_ms")
    op.drop_column("lp_pipeline_logs", "stage_output_json")
    op.drop_column("lp_pipeline_logs", "source_type")
    op.drop_column("lp_pipeline_logs", "source_full")
