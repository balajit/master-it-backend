"""Shared scope anchors used by the ``lp_*`` blocks."""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.rp_models import ScopeAnchor

# Canonical, DB-portable comparison against ``lp_documents.id``: PostgreSQL
# renders uuid->text with dashes, SQLite stores CHAR(32) without them.  Both
# sides are normalised to hex so the same generated SQL works on either engine.
LP_DOC_SCOPE_PREDICATE = (
    "REPLACE(CAST(lp_documents.id AS TEXT), '-', '') = REPLACE(:lp_document_uuid, '-', '')"
)

LP_DOC_SCOPE_ANCHOR = ScopeAnchor(
    table="lp_documents",
    predicate=LP_DOC_SCOPE_PREDICATE,
    params=["lp_document_uuid"],
)
