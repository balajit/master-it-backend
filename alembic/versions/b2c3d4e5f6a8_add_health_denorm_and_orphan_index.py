"""Add health denorm to lp_documents, v_document_health view, orphan index.

Wave 5 — aggregation.

Revision ID: b2c3d4e5f6a8
Revises: a1b2c3d4e5f7
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from learning_platform.infrastructure.persistence.models.base import JsonType

revision: str = "b2c3d4e5f6a8"
down_revision: str | None = "a1b2c3d4e5f7"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("lp_documents", sa.Column("last_pipeline_status", sa.Text(), nullable=True))
    op.add_column("lp_documents", sa.Column("last_pipeline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("lp_documents", sa.Column("last_process_id", sa.Uuid(), nullable=True))
    op.add_column("lp_documents", sa.Column("downstream_counts", JsonType, nullable=True))
    op.create_index(
        "ix_lp_documents_last_pipeline_status",
        "lp_documents",
        ["last_pipeline_status"],
        postgresql_where=sa.text("last_pipeline_status IS NOT NULL"),
        sqlite_where=sa.text("last_pipeline_status IS NOT NULL"),
    )
    # No FK for last_process_id — denorm cache, must not create graph edge (see scope.py root detection)
    # Backfill last_process_id from most recent process by abs_path
    op.execute(sa.text("""
        UPDATE lp_documents
        SET last_process_id = (
            SELECT p.id FROM lp_document_process p
            WHERE p.abs_path = lp_documents.source
            ORDER BY p.created_at DESC LIMIT 1
        )
        WHERE last_process_id IS NULL
    """))
    # Orphan detection index on logs
    op.create_index(
        "ix_lp_pipeline_logs_orphan",
        "lp_pipeline_logs",
        ["id"],
        postgresql_where=sa.text("document_process_id IS NULL AND document_id IS NULL"),
        sqlite_where=sa.text("document_process_id IS NULL AND document_id IS NULL"),
    )
    # Portable view creation (no CREATE OR REPLACE) — downstream_counts kept as JSON
    op.execute(sa.text("DROP VIEW IF EXISTS v_document_health"))
    # Use dialect-appropriate JSON extraction: Postgres ->> vs SQLite json_extract
    bind = op.get_bind()
    dialect = bind.dialect.name if bind is not None else "postgresql"
    if dialect == "postgresql":
        op.execute(sa.text("""
            CREATE VIEW v_document_health AS
            SELECT
                d.id AS document_id,
                d.source,
                d.title,
                d.last_pipeline_status,
                d.last_pipeline_at,
                d.last_process_id,
                dp.status AS process_status,
                dp.error_code AS process_error_code,
                dp.error_message AS process_error_message,
                (SELECT count(*) FROM lp_pipeline_logs pl
                 WHERE pl.document_process_id = dp.id AND pl.result = 'failed') AS failed_stage_count,
                (d.downstream_counts->>'books')::int AS book_count,
                (d.downstream_counts->>'units')::int AS unit_count
            FROM lp_documents d
            LEFT JOIN lp_document_process dp ON dp.id = d.last_process_id
        """))
    else:
        op.execute(sa.text("""
            CREATE VIEW v_document_health AS
            SELECT
                d.id AS document_id,
                d.source,
                d.title,
                d.last_pipeline_status,
                d.last_pipeline_at,
                d.last_process_id,
                dp.status AS process_status,
                dp.error_code AS process_error_code,
                dp.error_message AS process_error_message,
                (SELECT count(*) FROM lp_pipeline_logs pl
                 WHERE pl.document_process_id = dp.id AND pl.result = 'failed') AS failed_stage_count,
                CAST(json_extract(d.downstream_counts, '$.books') AS INTEGER) AS book_count,
                CAST(json_extract(d.downstream_counts, '$.units') AS INTEGER) AS unit_count
            FROM lp_documents d
            LEFT JOIN lp_document_process dp ON dp.id = d.last_process_id
        """))


def downgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS v_document_health"))
    op.drop_index("ix_lp_pipeline_logs_orphan", table_name="lp_pipeline_logs")
    op.drop_index("ix_lp_documents_last_pipeline_status", table_name="lp_documents")
    op.drop_column("lp_documents", "downstream_counts")
    op.drop_column("lp_documents", "last_process_id")
    op.drop_column("lp_documents", "last_pipeline_at")
    op.drop_column("lp_documents", "last_pipeline_status")
