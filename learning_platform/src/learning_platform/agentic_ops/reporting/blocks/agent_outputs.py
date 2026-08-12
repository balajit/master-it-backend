"""Agent-output reporting block: sub-agent products and orchestrator tracking.

All agent output tables reference ``lp_book_lesson.id`` via a VARCHAR
``lesson_id`` (no DB FK — verified live: overlap with ``lp_lessons.id`` is
zero).  ``document_id`` is likewise VARCHAR with no FK.
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.blocks.defaults import LP_DOC_SCOPE_ANCHOR
from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ScopeAnchor,
    TableSpec,
    value_link,
)


def _agent_output_table(name: str) -> TableSpec:
    return TableSpec(
        name=name,
        links=[
            value_link(
                f"{name}.lesson_id->lp_book_lesson.id",
                name,
                "lp_book_lesson",
                "lesson_id",
                child_cast="text",
                parent_cast="text",
            ),
            value_link(
                f"{name}.document_id->lp_documents.id",
                name,
                "lp_documents",
                "document_id",
                child_cast="text",
                parent_cast="text",
            ),
        ],
    )


TABLES: list[TableSpec] = [
    _agent_output_table("lp_keywords"),
    _agent_output_table("lp_summaries"),
    _agent_output_table("lp_quiz_questions"),
    _agent_output_table("lp_practice_questions"),
    _agent_output_table("lp_agent_flashcards"),
    TableSpec(
        name="lp_agent_lesson_progress",
        links=[
            value_link(
                "lp_agent_lesson_progress.lesson_id->lp_book_lesson.id",
                "lp_agent_lesson_progress",
                "lp_book_lesson",
                "lesson_id",
                child_cast="text",
                parent_cast="text",
            ),
            value_link(
                "lp_agent_lesson_progress.document_id->lp_documents.id",
                "lp_agent_lesson_progress",
                "lp_documents",
                "document_id",
                child_cast="text",
                parent_cast="text",
            ),
            value_link(
                "lp_agent_lesson_progress.agent_process_id->lp_agent_process.id",
                "lp_agent_lesson_progress",
                "lp_agent_process",
                "agent_process_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_agent_lesson_completions",
        links=[
            value_link(
                "lp_agent_lesson_completions.lesson_id->lp_book_lesson.id",
                "lp_agent_lesson_completions",
                "lp_book_lesson",
                "lesson_id",
                child_cast="text",
                parent_cast="text",
            ),
            value_link(
                "lp_agent_lesson_completions.document_id->lp_documents.id",
                "lp_agent_lesson_completions",
                "lp_documents",
                "document_id",
                child_cast="text",
                parent_cast="text",
            ),
            value_link(
                "lp_agent_lesson_completions.agent_process_id->lp_agent_process.id",
                "lp_agent_lesson_completions",
                "lp_agent_process",
                "agent_process_id",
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
    name="agent_outputs",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
