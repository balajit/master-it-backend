"""Add error_code and stage timing columns.

Wave 3 — observability.

Revision ID: f3a4b5c6d7e8
Revises: e1f2a3b4c5d6
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# Single source of truth for CHECK values — matches PipelineErrorCode enum.
_ERROR_CODES = (
    "'PARSER_TIMEOUT','PARSER_OOM','PARSER_MALFORMED_PDF',"
    "'NORMALIZER_SCHEMA_VIOLATION',"
    "'ENRICHER_LLM_QUOTA','ENRICHER_LLM_TIMEOUT','ENRICHER_INVALID_JSON',"
    "'CONCEPT_DUPLICATE','CONCEPT_ORPHAN',"
    "'GRAPH_CYCLE','GRAPH_DISCONNECTED',"
    "'SEQUENCE_MISSING_PREREQ',"
    "'BOOK_RENDER_FAILED',"
    "'IO_NOT_FOUND','IO_PERMISSION','IO_CORRUPT',"
    "'UNKNOWN'"
)

revision: str = "f3a4b5c6d7e8"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("lp_document_process", sa.Column("error_code", sa.Text(), nullable=True))
    op.create_index(
        "ix_lp_document_process_error_code",
        "lp_document_process",
        ["error_code"],
        postgresql_where=sa.text("error_code IS NOT NULL"),
        sqlite_where=sa.text("error_code IS NOT NULL"),
    )
    op.execute(sa.text(
        f"ALTER TABLE lp_document_process ADD CONSTRAINT ck_lp_document_process_error_code "
        f"CHECK (error_code IN ({_ERROR_CODES}) OR error_code IS NULL)"
    ))

    op.add_column("lp_pipeline_logs", sa.Column("error_code", sa.Text(), nullable=True))
    op.execute(sa.text(
        f"ALTER TABLE lp_pipeline_logs ADD CONSTRAINT ck_lp_pipeline_logs_error_code "
        f"CHECK (error_code IN ({_ERROR_CODES}) OR error_code IS NULL)"
    ))

    op.add_column("lp_pipeline_logs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("lp_pipeline_logs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_lp_pipeline_logs_process_stage_time",
        "lp_pipeline_logs",
        ["document_process_id", "stage", "started_at"],
        postgresql_where=sa.text("started_at IS NOT NULL"),
        sqlite_where=sa.text("started_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_lp_pipeline_logs_process_stage_time", table_name="lp_pipeline_logs")
    op.drop_column("lp_pipeline_logs", "completed_at")
    op.drop_column("lp_pipeline_logs", "started_at")
    op.execute(sa.text("ALTER TABLE lp_pipeline_logs DROP CONSTRAINT ck_lp_pipeline_logs_error_code"))
    op.drop_column("lp_pipeline_logs", "error_code")
    op.execute(sa.text("ALTER TABLE lp_document_process DROP CONSTRAINT ck_lp_document_process_error_code"))
    op.drop_index("ix_lp_document_process_error_code", table_name="lp_document_process")
    op.drop_column("lp_document_process", "error_code")
