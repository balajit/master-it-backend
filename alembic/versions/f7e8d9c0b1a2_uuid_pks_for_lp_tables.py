"""Convert lp_* table primary keys from INTEGER to native UUID.

Revision ID: f7e8d9c0b1a2
Revises: fa172ee5f643
Create Date: 2026-08-12

Changes
-------
Every ``lp_*`` table whose primary key is an ``INTEGER`` autoincrement
(plus ``lp_roll_back_agent_action`` whose key is a ``VARCHAR(36)`` holding a
stringified UUID) is rebuilt with a native ``UUID`` primary key.  Reference
columns that are logically UUIDs (``document_id``, ``lesson_id``,
``agent_process_id``, ``document_process_id``, ``quiz_id``, ``practice_id``)
are converted from ``VARCHAR(36)`` / ``INTEGER`` to native ``UUID`` columns.

Migration strategy
------------------
This is a create-then-copy-then-drop rebuild (the pattern AGENTS.md sanctions
for renames, extended to a PK type change which cannot be done additively):

1. ``CREATE TABLE <table>__uuid`` mirroring the table with UUID key columns.
2. Copy rows with a deterministic, invertible id transform
   ``uuid = '00000000-0000-0000-0000-' || lpad(old_int, 12, '0')`` so
   integer FKs keep referential integrity and downgrade can restore the
   original integers.
3. ``DROP TABLE <table>`` (children before parents so FKs never dangle).
4. ``RENAME TABLE <table>__uuid`` → ``<table>``.

Reference columns that already hold UUID strings are cast in place
(``::uuid`` on PostgreSQL, hex-normalised on SQLite).  Tables with zero rows
still get rebuilt so the schema is uniform.

The transformation is fully portable: the SQL is emitted per-dialect for
PostgreSQL and SQLite.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "f7e8d9c0b1a2"
down_revision: str | None = "fa172ee5f643"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


# ── dialect-aware id transforms ─────────────────────────────────────────────

def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _int_to_uuid(expr: str, is_postgres: bool) -> str:
    """Deterministic, invertible int → uuid (zero-padded 12-digit tail)."""
    if is_postgres:
        return (
            "('00000000-0000-0000-0000-' || lpad(({0})::text, 12, '0'))::uuid".format(
                expr
            )
        )
    # SQLite: SQLAlchemy Uuid stores 32-char lowercase hex without dashes.
    return f"'000000000000000000000000' || substr('000000000000' || CAST(({expr}) AS TEXT), -12)"


def _str_to_uuid(expr: str, is_postgres: bool) -> str:
    """Cast an existing UUID string (VARCHAR) column to a native uuid."""
    if is_postgres:
        return f"({expr})::uuid"
    # Normalise dashed uuid strings to SQLAlchemy's 32-hex storage form.
    return f"replace(lower(COALESCE(({expr}), '')), '-', '')"


def _uuid_to_int(expr: str, is_postgres: bool) -> str:
    """Reverse of ``_int_to_uuid``: uuid → original int."""
    if is_postgres:
        # PostgreSQL substr(text, -n) does NOT mean "last n chars" (it returns
        # the whole tail), so use right() to take the zero-padded 12 digits.
        return f"CAST(right(({expr})::text, 12) AS integer)"
    return f"CAST(substr(({expr}), -12) AS INTEGER)"


def _uuid_to_str(expr: str, is_postgres: bool) -> str:
    """Reverse of ``_str_to_uuid``: uuid → dashed uuid string."""
    if is_postgres:
        return f"({expr})::text"
    return (
        f"(lower(substr({expr},1,8)) || '-' || lower(substr({expr},9,4)) || '-' || "
        f"lower(substr({expr},13,4)) || '-' || lower(substr({expr},17,4)) || '-' || "
        f"lower(substr({expr},21,12)))"
    )


# ── helpers ─────────────────────────────────────────────────────────────────

def _copy(table: str, mapping: dict[str, str], suffix: str) -> None:
    """Copy ``table`` into ``table{suffix}`` applying ``mapping`` (col → source)."""
    cols = ", ".join(mapping)
    exprs = ", ".join(mapping.values())
    op.execute(
        sa.text(
            f"INSERT INTO {table}{suffix} ({cols}) "
            f"SELECT {exprs} FROM {table}"
        )
    )


def _create_indexes(table: str) -> None:
    for index in INDEXES.get(table, []):
        name, cols = index[:2]
        kwargs = index[2] if len(index) > 2 else {}
        op.create_index(name, table, list(cols), **kwargs)


def _create_unique_constraints(table: str) -> None:
    for name, cols in UNIQUE_CONSTRAINTS.get(table, []):
        op.create_unique_constraint(name, table, list(cols))


def _columns_without_named_uniques(table: str, spec: list) -> list:
    """Return the create-table spec minus named UniqueConstraint objects.

    Named unique constraints cannot be created on the temp table while the
    original table still exists (PostgreSQL index names are schema-global), so
    they are created on the renamed table afterwards.
    """
    return [item for item in spec if not isinstance(item, sa.UniqueConstraint)]


def _convert(table: str, is_postgres: bool) -> None:
    """Rebuild a table whose id changes int/str → uuid (create-copy-drop-rename)."""
    op.create_table(
        f"{table}__uuid", *_columns_without_named_uniques(table, UUID_COLUMNS[table])
    )
    _copy(table, _build_copy_up(is_postgres)[table], "__uuid")
    op.drop_table(table)
    op.rename_table(f"{table}__uuid", table)
    _create_indexes(table)
    _create_unique_constraints(table)


def _restore(table: str, is_postgres: bool) -> None:
    """Reverse of ``_convert``: rebuild a table whose id changes uuid → int/str."""
    op.create_table(
        f"{table}__int", *_columns_without_named_uniques(table, INT_COLUMNS[table])
    )
    _copy(table, _build_copy_down(is_postgres)[table], "__int")
    op.drop_table(table)
    op.rename_table(f"{table}__int", table)
    _create_indexes(table)
    _create_unique_constraints(table)


def _create_foreign_keys() -> None:
    op.create_foreign_key(
        "lp_pipeline_logs_document_process_id_fkey",
        "lp_pipeline_logs",
        "lp_document_process",
        ["document_process_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_quizzes_section_id_fkey",
        "lp_quizzes",
        "sections",
        ["section_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_practices_section_id_fkey",
        "lp_practices",
        "sections",
        ["section_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_user_quiz_progress_quiz_id_fkey",
        "lp_user_quiz_progress",
        "lp_quizzes",
        ["quiz_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_user_quiz_progress_user_id_fkey",
        "lp_user_quiz_progress",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_user_practice_progress_practice_id_fkey",
        "lp_user_practice_progress",
        "lp_practices",
        ["practice_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_user_practice_progress_user_id_fkey",
        "lp_user_practice_progress",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "lp_reviewer_page_result_reviewer_run_id_fkey",
        "lp_reviewer_page_result",
        "lp_reviewer_run",
        ["reviewer_run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "lp_reviewer_page_result_lp_documents_id_fkey",
        "lp_reviewer_page_result",
        "lp_documents",
        ["lp_documents_id"],
        ["id"],
        ondelete="CASCADE",
    )


# ── per-table schema specs ──────────────────────────────────────────────────
# Conversion order drops children before parents so FKs never dangle.

_TABLES: tuple[str, ...] = (
    "lp_pipeline_logs",
    "lp_user_quiz_progress",
    "lp_user_practice_progress",
    "lp_document_process",
    "lp_quizzes",
    "lp_practices",
    "lp_agent_lesson_progress",
    "lp_agent_lesson_completions",
    "lp_agent_process",
    "lp_book_process",
    "lp_keywords",
    "lp_summaries",
    "lp_quiz_questions",
    "lp_practice_questions",
    "lp_agent_flashcards",
    "lp_reviewer_page_result",
    "lp_roll_back_agent_action",
)

UUID_COLUMNS: dict[str, list[sa.Column]] = {
    "lp_pipeline_logs": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=512), nullable=False),
        sa.Column("stage", sa.String(length=128), nullable=False),
        sa.Column("output", sa.String(length=1024), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("document_process_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_user_quiz_progress": [
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("quiz_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("completed_at", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("user_id", "quiz_id"),
    ],
    "lp_user_practice_progress": [
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("practice_id", sa.Uuid(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("best_score", sa.Float(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "practice_id"),
    ],
    "lp_document_process": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=512), nullable=False),
        sa.Column("abs_path", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("run_mode", sa.String(length=16), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("last_completed_stage", sa.String(length=64), nullable=True),
        sa.Column("failed_stage", sa.String(length=64), nullable=True),
        sa.Column("resume_state", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_quizzes": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_practices": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("required_correct", sa.Integer(), nullable=False),
        sa.Column("total_questions", sa.Integer(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("practice_type", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_agent_lesson_progress": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("agent_process_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("missing_agents", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "agent_process_id", "lesson_id", name="uq_agent_lesson_progress"
        ),
    ],
    "lp_agent_lesson_completions": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("agent_process_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("agent_type", sa.String(length=32), nullable=False),
        sa.Column(
            "ran_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "agent_process_id",
            "lesson_id",
            "agent_type",
            name="uq_agent_lesson_completion",
        ),
    ],
    "lp_agent_process": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default="3", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_book_process": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_keywords": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_summaries": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_quiz_questions": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("choices", sa.Text(), nullable=False),
        sa.Column("correct_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_practice_questions": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("choices", sa.Text(), nullable=False),
        sa.Column("correct_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_agent_flashcards": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("front", sa.Text(), nullable=False),
        sa.Column("back", sa.Text(), nullable=False),
        sa.Column(
            "source_type",
            sa.String(length=32),
            server_default="agent",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_reviewer_page_result": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_run_id", sa.Uuid(), nullable=False),
        sa.Column("lp_documents_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("review_status", sa.String(length=64), nullable=False),
        sa.Column("review_error", sa.Text(), nullable=True),
        sa.Column("extracted_text_char_count", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("strengths", sa.JSON(), nullable=True),
        sa.Column("issues", sa.JSON(), nullable=True),
        sa.Column("recommendations", sa.JSON(), nullable=True),
        sa.Column("verdict", sa.String(length=32), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
    "lp_roll_back_agent_action": [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(length=255), nullable=False),
        sa.Column("target_key", sa.String(length=64), nullable=False),
        sa.Column("precheck_passed", sa.Boolean(), nullable=False),
        sa.Column("target_summary", sa.JSON(), nullable=True),
        sa.Column("undo_steps", sa.JSON(), nullable=True),
        sa.Column("integrity_hash", sa.String(length=64), nullable=False),
        sa.Column("affected_row_count", sa.Integer(), nullable=False),
        sa.Column("affected_file_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    ],
}

# Column copy order per table (target column name; int/str cast info comes from
# _INT_FROM_COLUMNS / _STR_FROM_COLUMNS below).  Expressions are built lazily
# per-dialect inside upgrade()/downgrade() via _build_copy_up/_build_copy_down.
_COPY_COLUMNS: dict[str, list[str]] = {
    "lp_pipeline_logs": [
        "id", "source", "stage", "output", "result", "created_at",
        "document_process_id",
    ],
    "lp_user_quiz_progress": [
        "user_id", "quiz_id", "score", "completed_at",
    ],
    "lp_user_practice_progress": [
        "user_id", "practice_id", "attempts", "best_score", "status",
    ],
    "lp_document_process": [
        "id", "source", "abs_path", "status", "run_mode", "retry_count",
        "max_retries", "last_completed_stage", "failed_stage", "resume_state",
        "error_message", "created_at", "updated_at",
    ],
    "lp_quizzes": [
        "id", "section_id", "title", "created_at", "updated_at",
    ],
    "lp_practices": [
        "id", "section_id", "title", "required_correct", "total_questions",
        "display_order", "practice_type", "created_at", "updated_at",
    ],
    "lp_agent_lesson_progress": [
        "id", "agent_process_id", "document_id", "lesson_id", "status",
        "missing_agents", "error_message", "created_at", "updated_at",
    ],
    "lp_agent_lesson_completions": [
        "id", "agent_process_id", "document_id", "lesson_id", "agent_type",
        "ran_at",
    ],
    "lp_agent_process": [
        "id", "document_id", "status", "retry_count", "max_retries",
        "error_message", "created_at", "updated_at",
    ],
    "lp_book_process": [
        "id", "document_id", "status", "retry_count", "max_retries",
        "error_message", "created_at", "updated_at",
    ],
    "lp_keywords": [
        "id", "document_id", "lesson_id", "term", "definition", "created_at",
    ],
    "lp_summaries": [
        "id", "document_id", "lesson_id", "content", "created_at",
    ],
    "lp_quiz_questions": [
        "id", "document_id", "lesson_id", "question", "choices",
        "correct_index", "explanation", "created_at",
    ],
    "lp_practice_questions": [
        "id", "document_id", "lesson_id", "question", "choices",
        "correct_index", "explanation", "created_at",
    ],
    "lp_agent_flashcards": [
        "id", "document_id", "lesson_id", "front", "back", "source_type",
        "created_at",
    ],
    "lp_reviewer_page_result": [
        "id", "reviewer_run_id", "lp_documents_id", "page_number",
        "review_status", "review_error", "extracted_text_char_count",
        "summary", "strengths", "issues", "recommendations", "verdict",
        "confidence", "metadata", "created_at",
    ],
    "lp_roll_back_agent_action": [
        "id", "action_type", "tool_name", "status", "reason", "requested_by",
        "target_key", "precheck_passed", "target_summary", "undo_steps",
        "integrity_hash", "affected_row_count", "affected_file_count",
        "error_message", "prepared_at", "applied_at", "canceled_at",
        "rolled_back_at", "expires_at", "created_at", "updated_at",
    ],
}

# Columns whose old type was INTEGER (id is int; agent/document/quiz/practice ids).
_INT_FROM_COLUMNS: dict[str, set[str]] = {
    "lp_pipeline_logs": {"id", "document_process_id"},
    "lp_user_quiz_progress": {"quiz_id"},
    "lp_user_practice_progress": {"practice_id"},
    "lp_document_process": {"id"},
    "lp_quizzes": {"id"},
    "lp_practices": {"id"},
    "lp_agent_lesson_progress": {"id", "agent_process_id"},
    "lp_agent_lesson_completions": {"id", "agent_process_id"},
    "lp_agent_process": {"id"},
    "lp_book_process": {"id"},
    "lp_keywords": {"id"},
    "lp_summaries": {"id"},
    "lp_quiz_questions": {"id"},
    "lp_practice_questions": {"id"},
    "lp_agent_flashcards": {"id"},
    "lp_reviewer_page_result": {"id"},
    "lp_roll_back_agent_action": set(),
}

# Columns whose old type was VARCHAR(36) holding a UUID string.
_STR_FROM_COLUMNS: dict[str, set[str]] = {
    "lp_agent_process": {"document_id"},
    "lp_book_process": {"document_id"},
    "lp_agent_lesson_progress": {"document_id", "lesson_id"},
    "lp_agent_lesson_completions": {"document_id", "lesson_id"},
    "lp_keywords": {"document_id", "lesson_id"},
    "lp_summaries": {"document_id", "lesson_id"},
    "lp_quiz_questions": {"document_id", "lesson_id"},
    "lp_practice_questions": {"document_id", "lesson_id"},
    "lp_agent_flashcards": {"document_id", "lesson_id"},
    "lp_reviewer_page_result": {"reviewer_run_id", "lp_documents_id"},
    "lp_roll_back_agent_action": {"id"},
}


def _src_is_int_cast(table: str, col: str) -> bool:
    """Was ``col`` an INTEGER in the pre-migration schema?"""
    return col in _INT_FROM_COLUMNS.get(table, set())


def _src_is_str_cast(table: str, col: str) -> bool:
    """Was ``col`` a VARCHAR holding a UUID string in the pre-migration schema?"""
    return col in _STR_FROM_COLUMNS.get(table, set())


def _build_copy_up(is_postgres: bool) -> dict[str, dict[str, str]]:
    """Per-table mapping: target column → source expression (int/str → uuid)."""
    up: dict[str, dict[str, str]] = {}
    for table, cols in _COPY_COLUMNS.items():
        mapping: dict[str, str] = {}
        for col in cols:
            if _src_is_int_cast(table, col):
                mapping[col] = _int_to_uuid(col, is_postgres)
            elif _src_is_str_cast(table, col):
                mapping[col] = _str_to_uuid(col, is_postgres)
            else:
                mapping[col] = col
        up[table] = mapping
    return up


def _build_copy_down(is_postgres: bool) -> dict[str, dict[str, str]]:
    """Per-table mapping: target column → source expression (uuid → int/str).

    References the uuid-keyed table's columns directly (the source table during
    downgrade), so transforms are applied to column names, not expressions.
    """
    down: dict[str, dict[str, str]] = {}
    for table, cols in _COPY_COLUMNS.items():
        mapping: dict[str, str] = {}
        for col in cols:
            if _src_is_int_cast(table, col):
                mapping[col] = _uuid_to_int(col, is_postgres)
            elif _src_is_str_cast(table, col):
                mapping[col] = _uuid_to_str(col, is_postgres)
            else:
                mapping[col] = col
        down[table] = mapping
    return down

# Original INTEGER-keyed schema used by downgrade.
INT_COLUMNS: dict[str, list[sa.Column]] = {}


def _build_int_columns() -> None:
    """Derive the original int schema from the uuid schema + id column maps."""
    for table in _TABLES:
        cols: list[sa.Column] = []
        for col in UUID_COLUMNS[table]:
            if isinstance(col, sa.Column):
                name = col.name
                if name in _INT_FROM_COLUMNS.get(table, set()):
                    new_col = sa.Column(name, sa.Integer(), nullable=col.nullable)
                elif name in _STR_FROM_COLUMNS.get(table, set()):
                    new_col = sa.Column(name, sa.String(length=36), nullable=col.nullable)
                else:
                    new_col = col.copy()
                # Strip Uuid/native defaults that cannot live on integer columns.
                if name in _INT_FROM_COLUMNS.get(table, set()) and name == "id":
                    new_col.autoincrement = True
                cols.append(new_col)
            else:
                # Constraint objects (PrimaryKey/UniqueConstraint) carry over.
                cols.append(col)
        INT_COLUMNS[table] = cols


_build_int_columns()


# Named UNIQUE constraints (re-created after the rename; see
# _columns_without_named_uniques).  Constraint-backed indexes are excluded from
# schema-sync comparisons, so only models/DB need identical columns + indexes.
UNIQUE_CONSTRAINTS: dict[str, list[tuple[str, list[str]]]] = {
    "lp_agent_lesson_progress": [
        ("uq_agent_lesson_progress", ["agent_process_id", "lesson_id"])
    ],
    "lp_agent_lesson_completions": [
        (
            "uq_agent_lesson_completion",
            ["agent_process_id", "lesson_id", "agent_type"],
        )
    ],
}


# Partial-unique / plain indexes (name, cols, kwargs).
INDEXES: dict[str, list[tuple]] = {
    "lp_pipeline_logs": [("ix_lp_pipeline_logs_document_process_id", ["document_process_id"])],
    "lp_document_process": [
        (
            "uq_lp_document_process_active_abs_path",
            ["abs_path"],
            {
                "unique": True,
                "postgresql_where": sa.text("status IN ('pending','processing')"),
                "sqlite_where": sa.text("status IN ('pending','processing')"),
            },
        )
    ],
    "lp_quizzes": [("idx_lp_quizzes_section_id", ["section_id"])],
    "lp_practices": [("idx_lp_practices_section_id", ["section_id", "display_order"])],
    "lp_agent_lesson_progress": [
        ("idx_lp_agent_lesson_progress_run", ["agent_process_id"]),
        ("idx_lp_agent_lesson_progress_document_id", ["document_id"]),
    ],
    "lp_agent_lesson_completions": [
        ("idx_lp_agent_lesson_completions_run", ["agent_process_id", "lesson_id"]),
        ("idx_lp_agent_lesson_completions_document_id", ["document_id"]),
    ],
    "lp_agent_process": [
        ("idx_lp_agent_process_document_id", ["document_id"]),
        ("idx_lp_agent_process_status", ["status"]),
    ],
    "lp_keywords": [
        ("idx_lp_keywords_document_id", ["document_id"]),
        ("idx_lp_keywords_lesson_id", ["lesson_id"]),
    ],
    "lp_summaries": [
        ("idx_lp_summaries_document_id", ["document_id"]),
        ("idx_lp_summaries_lesson_id", ["lesson_id"]),
    ],
    "lp_quiz_questions": [
        ("idx_lp_quiz_questions_document_id", ["document_id"]),
        ("idx_lp_quiz_questions_lesson_id", ["lesson_id"]),
    ],
    "lp_practice_questions": [
        ("idx_lp_practice_questions_document_id", ["document_id"]),
        ("idx_lp_practice_questions_lesson_id", ["lesson_id"]),
    ],
    "lp_agent_flashcards": [
        ("idx_lp_agent_flashcards_document_id", ["document_id"]),
        ("idx_lp_agent_flashcards_lesson_id", ["lesson_id"]),
    ],
    "lp_reviewer_page_result": [
        ("ix_lp_reviewer_page_result_reviewer_run_id", ["reviewer_run_id"]),
        ("ix_lp_reviewer_page_result_lp_documents_id", ["lp_documents_id"]),
        ("ix_lp_reviewer_page_result_review_status", ["review_status"]),
    ],
    "lp_roll_back_agent_action": [
        ("idx_lp_roll_back_agent_action_status", ["status"]),
        ("idx_lp_roll_back_agent_action_created_at", ["created_at"]),
        ("idx_lp_roll_back_agent_action_action_type", ["action_type"]),
        (
            "uq_lp_roll_back_agent_action_prepared_target_key",
            ["target_key"],
            {
                "unique": True,
                "postgresql_where": sa.text("status = 'prepared'"),
                "sqlite_where": sa.text("status = 'prepared'"),
            },
        ),
    ],
}


def upgrade() -> None:
    is_postgres = _is_postgres()
    for table in _TABLES:
        _convert(table, is_postgres)
    _create_foreign_keys()


def downgrade() -> None:
    is_postgres = _is_postgres()
    # Children must be restored before their parents so FK references never dangle.
    for table in _TABLES:
        _restore(table, is_postgres)
    _create_foreign_keys()
