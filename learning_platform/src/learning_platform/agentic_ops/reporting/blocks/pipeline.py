"""Pipeline reporting block: document processing and its immediate products.

Root: ``lp_document_process``.  ``lp_documents`` is the effective root of the
``lp_*`` study-plan chains; it links back to the process via a path link
(``source`` = ``abs_path``).
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.blocks.defaults import LP_DOC_SCOPE_ANCHOR
from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ExpectedNonEmpty,
    ScopeAnchor,
    TableSpec,
    fk_link,
    path_link,
    value_link,
)

TABLES: list[TableSpec] = [
    TableSpec(
        name="lp_document_process",
        is_root=True,
    ),
    TableSpec(
        name="lp_pipeline_logs",
        links=[
            fk_link(
                "lp_pipeline_logs.document_process_id->lp_document_process.id",
                "lp_pipeline_logs",
                "lp_document_process",
                "document_process_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_documents",
        is_root=True,
        links=[
            path_link(
                "lp_documents.source->lp_document_process.abs_path",
                "lp_documents",
                "lp_document_process",
                "source",
                "abs_path",
            ),
        ],
        required_columns=["source"],
        expected_non_empty={
            "document": ExpectedNonEmpty(
                severity="warning",
                reason="lp_documents should contain canonical representation for scoped document",
                related_tables=["lp_book_chapter", "lp_book_lesson"],
            ),
        },
    ),
    TableSpec(
        name="lp_book_process",
        links=[
            value_link(
                "lp_book_process.document_id->lp_documents.id",
                "lp_book_process",
                "lp_documents",
                "document_id",
                child_cast="text",
                parent_cast="text",
            ),
        ],
    ),
    TableSpec(
        name="lp_document_images",
        links=[
            value_link(
                "lp_document_images.document_id->lp_documents.id",
                "lp_document_images",
                "lp_documents",
                "document_id",
            ),
        ],
        excluded_row_columns=["image_data"],
    ),
    TableSpec(
        name="lp_reviewer_run",
        links=[
            fk_link(
                "lp_reviewer_run.resolved_lp_documents_id->lp_documents.id",
                "lp_reviewer_run",
                "lp_documents",
                "resolved_lp_documents_id",
            ),
            value_link(
                "lp_reviewer_run.requested_lp_documents_id->lp_documents.id",
                "lp_reviewer_run",
                "lp_documents",
                "requested_lp_documents_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_reviewer_page_result",
        links=[
            fk_link(
                "lp_reviewer_page_result.reviewer_run_id->lp_reviewer_run.id",
                "lp_reviewer_page_result",
                "lp_reviewer_run",
                "reviewer_run_id",
            ),
            fk_link(
                "lp_reviewer_page_result.lp_documents_id->lp_documents.id",
                "lp_reviewer_page_result",
                "lp_documents",
                "lp_documents_id",
            ),
        ],
    ),
]

ANCHORS = {
    "global": ScopeAnchor(table=None, predicate="1=1"),
    "course": ScopeAnchor(table=None, predicate="1=0"),
    "document": LP_DOC_SCOPE_ANCHOR,
}

BLOCK = BlockSpec(
    name="pipeline",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
