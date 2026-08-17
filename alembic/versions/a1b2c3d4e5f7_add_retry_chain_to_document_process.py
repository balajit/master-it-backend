"""Add retry chain columns to lp_document_process.

Wave 4 — lineage.

Revision ID: a1b2c3d4e5f7
Revises: f3a4b5c6d7e8
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f7"
down_revision: str | None = "f3a4b5c6d7e8"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("lp_document_process", sa.Column("original_process_id", sa.Uuid(), nullable=True))
    op.add_column("lp_document_process", sa.Column("root_process_id", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_lp_document_process_original_process_id",
        "lp_document_process",
        ["original_process_id"],
        postgresql_where=sa.text("original_process_id IS NOT NULL"),
        sqlite_where=sa.text("original_process_id IS NOT NULL"),
    )
    op.create_index(
        "ix_lp_document_process_root_process_id",
        "lp_document_process",
        ["root_process_id"],
        postgresql_where=sa.text("root_process_id IS NOT NULL"),
        sqlite_where=sa.text("root_process_id IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_lp_document_process_original_process_id",
        "lp_document_process",
        "lp_document_process",
        ["original_process_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_lp_document_process_root_process_id",
        "lp_document_process",
        "lp_document_process",
        ["root_process_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_lp_document_process_root_process_id", "lp_document_process", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_lp_document_process_original_process_id", "lp_document_process", type_="foreignkey"
    )
    op.drop_index("ix_lp_document_process_root_process_id", table_name="lp_document_process")
    op.drop_index("ix_lp_document_process_original_process_id", table_name="lp_document_process")
    op.drop_column("lp_document_process", "root_process_id")
    op.drop_column("lp_document_process", "original_process_id")
