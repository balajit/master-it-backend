"""Recreate partial unique index on lp_user_flashcards_request.

Revision ID: fa172ee5f643
Revises: e8f9721937fd
Create Date: 2026-08-07 20:42:41.496602

Changes
-------
1. Recreate uq_user_flashcards_request_active on lp_user_flashcards_request.

The baseline migration created the partial unique index on the legacy
``user_flashcards_request`` table.  Migration 8d21271740ae renamed the table to
``lp_user_flashcards_request`` but dropped the index without recreating it, so
concurrent ``generate`` calls for the same target were no longer deduplicated by
the database.  This migration restores the index so the concurrency guarantee
lives in migrations, not in server-side ``create_all``.

The ``CREATE UNIQUE INDEX IF NOT EXISTS`` form keeps the migration idempotent
for databases where the index was already materialised by ``create_all``.
"""

from __future__ import annotations

from alembic import op

revision: str = "fa172ee5f643"
down_revision: str | None = "e8f9721937fd"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_flashcards_request_active "
        "ON lp_user_flashcards_request (scope, target_id) "
        "WHERE status IN ('pending', 'in_progress')"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_user_flashcards_request_active")
