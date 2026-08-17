"""Document health denormalization helper (Wave 5).

Keeps ``lp_documents.last_pipeline_*`` in sync with ``lp_document_process``
and downstream counts. Call in same transaction as status transition.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def refresh_document_health(
    session: AsyncSession,
    document_id: uuid.UUID,
) -> None:
    """Refresh denormalized health columns for a single document.

    Idempotent — safe to call multiple times or from nightly reconciliation.
    """
    # Use Python-side counts to stay portable (avoid json_object vs json_build_object dialect split)
    from sqlalchemy import select, func

    from learning_platform.infrastructure.persistence.models.book import BookRow
    from learning_platform.infrastructure.persistence.models.learning_unit import LearningUnitRow

    # Use hex for SQLite UUID binding (stored as 32-char hex without dashes)
    _doc_hex = document_id.hex if hasattr(document_id, "hex") else str(document_id).replace("-", "")
    book_cnt = (
        await session.execute(
            text("SELECT count(*) FROM lp_books WHERE document_id = :doc_id"),
            {"doc_id": _doc_hex},
        )
    ).scalar() or 0
    unit_cnt = (
        await session.execute(
            text("SELECT count(*) FROM lp_learning_units WHERE document_id = :doc_id"),
            {"doc_id": _doc_hex},
        )
    ).scalar() or 0
    downstream = json.dumps({"books": int(book_cnt), "units": int(unit_cnt)})
    await session.execute(
        text("""
            UPDATE lp_documents
            SET last_process_id = (
                SELECT p.id FROM lp_document_process p
                WHERE p.abs_path = lp_documents.source
                ORDER BY p.created_at DESC LIMIT 1
            ),
            last_pipeline_status = (
                SELECT CASE p.status
                    WHEN 'completed' THEN 'success'
                    WHEN 'failed' THEN 'failed'
                    WHEN 'processing' THEN 'processing'
                    WHEN 'pending' THEN 'pending'
                    ELSE 'unknown' END
                FROM lp_document_process p
                WHERE p.abs_path = lp_documents.source
                ORDER BY p.created_at DESC LIMIT 1
            ),
            last_pipeline_at = (
                SELECT p.updated_at FROM lp_document_process p
                WHERE p.abs_path = lp_documents.source
                ORDER BY p.created_at DESC LIMIT 1
            ),
            downstream_counts = :downstream
            WHERE id = :doc_id
        """),
        {"doc_id": _doc_hex, "downstream": downstream},
    )


async def refresh_all_document_health(session: AsyncSession) -> int:
    """Nightly reconciliation — refresh all documents. Returns rowcount."""
    result = await session.execute(text("""
        UPDATE lp_documents
        SET last_process_id = (
            SELECT p.id FROM lp_document_process p
            WHERE p.abs_path = lp_documents.source
            ORDER BY p.created_at DESC LIMIT 1
        ),
        last_pipeline_status = (
            SELECT CASE p.status
                WHEN 'completed' THEN 'success'
                WHEN 'failed' THEN 'failed'
                WHEN 'processing' THEN 'processing'
                WHEN 'pending' THEN 'pending'
                ELSE 'unknown' END
            FROM lp_document_process p
            WHERE p.abs_path = lp_documents.source
            ORDER BY p.created_at DESC LIMIT 1
        ),
        last_pipeline_at = (
            SELECT p.updated_at FROM lp_document_process p
            WHERE p.abs_path = lp_documents.source
            ORDER BY p.created_at DESC LIMIT 1
        )
        WHERE 1=1
    """))
    return result.rowcount or 0
