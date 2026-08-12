"""Book reporting block: chapter -> lesson -> page -> item, plus the agent
job queue rows created after book assembly.
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.blocks.defaults import LP_DOC_SCOPE_ANCHOR
from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ScopeAnchor,
    TableSpec,
    fk_link,
    value_link,
)

TABLES: list[TableSpec] = [
    TableSpec(
        name="lp_book_chapter",
        links=[
            fk_link(
                "lp_book_chapter.document_id->lp_documents.id",
                "lp_book_chapter",
                "lp_documents",
                "document_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_book_lesson",
        links=[
            fk_link(
                "lp_book_lesson.chapter_id->lp_book_chapter.id",
                "lp_book_lesson",
                "lp_book_chapter",
                "chapter_id",
            ),
        ],
        required_columns=["title"],
    ),
    TableSpec(
        name="lp_book_page",
        links=[
            fk_link(
                "lp_book_page.lesson_id->lp_book_lesson.id",
                "lp_book_page",
                "lp_book_lesson",
                "lesson_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_book_item",
        links=[
            fk_link(
                "lp_book_item.page_id->lp_book_page.id",
                "lp_book_item",
                "lp_book_page",
                "page_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_agent_process",
        links=[
            value_link(
                "lp_agent_process.document_id->lp_documents.id",
                "lp_agent_process",
                "lp_documents",
                "document_id",
                child_cast="text",
                parent_cast="text",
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
    name="book",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
