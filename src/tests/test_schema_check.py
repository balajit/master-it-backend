"""Unit tests for database.schema_check drift comparison."""

from __future__ import annotations

from database.schema_check import (
    ColumnMap,
    IndexMap,
    SchemaReport,
    compare_schemas,
)


def _run(
    model_columns: ColumnMap,
    db_columns: ColumnMap,
    model_indexes: IndexMap,
    db_indexes: IndexMap,
) -> SchemaReport:
    return compare_schemas(model_columns, db_columns, model_indexes, db_indexes)


def test_identical_schemas_are_ok() -> None:
    report = _run(
        {"users": {"id", "email"}},
        {"users": {"id", "email"}},
        {"users": {("ix_users_email", False, False)}},
        {"users": {("ix_users_email", False, False)}},
    )
    assert report.ok
    assert report.summary() == "schema OK: metadata and database are in sync"


def test_missing_table_reported() -> None:
    report = _run(
        {"users": {"id"}, "orders": {"id"}},
        {"users": {"id"}},
        {},
        {},
    )
    assert not report.ok
    assert report.missing_tables == ["orders"]
    assert report.extra_tables == []


def test_extra_table_reported() -> None:
    report = _run(
        {"users": {"id"}},
        {"users": {"id"}, "legacy_thing": {"id"}},
        {},
        {},
    )
    assert not report.ok
    assert report.extra_tables == ["legacy_thing"]
    assert report.missing_tables == []


def test_column_drift_both_directions_reported() -> None:
    report = _run(
        {"users": {"id", "email", "phone"}},
        {"users": {"id", "email", "age"}},
        {},
        {},
    )
    assert not report.ok
    assert report.missing_columns == {"users": ["phone"]}
    assert report.extra_columns == {"users": ["age"]}


def test_missing_index_reported() -> None:
    report = _run(
        {"users": {"id"}},
        {"users": {"id"}},
        {"users": {("ix_users_email", False, False)}},
        {"users": set()},
    )
    assert not report.ok
    assert report.missing_indexes == {"users": [("ix_users_email", False, False)]}


def test_extra_database_index_is_tolerated() -> None:
    report = _run(
        {"users": {"id"}},
        {"users": {"id"}},
        {"users": set()},
        {"users": {("ix_users_email", False, False)}},
    )
    assert report.ok


def test_index_unique_flag_mismatch_reported() -> None:
    report = _run(
        {"users": {"id"}},
        {"users": {"id"}},
        {"users": {("uq_users_email", True, False)}},
        {"users": {("uq_users_email", False, False)}},
    )
    assert not report.ok
    assert report.missing_indexes == {"users": [("uq_users_email", True, False)]}


def test_partial_index_becoming_full_index_reported() -> None:
    report = _run(
        {"lp_user_flashcards_request": {"id"}},
        {"lp_user_flashcards_request": {"id"}},
        {"lp_user_flashcards_request": {("uq_active", True, True)}},
        {"lp_user_flashcards_request": {("uq_active", True, False)}},
    )
    assert not report.ok
    assert report.missing_indexes == {
        "lp_user_flashcards_request": [("uq_active", True, True)]
    }


def test_predicate_text_is_not_compared_so_canonicalisation_is_harmless() -> None:
    report = _run(
        {"t": {"id"}},
        {"t": {"id"}},
        {"t": {("uq_x", True, True)}},
        {"t": {("uq_x", True, True)}},
    )
    assert report.ok


def test_summary_lists_drift_kinds() -> None:
    report = _run(
        {"users": {"id", "email"}},
        {"users": {"id"}},
        {"users": {("ix_users_email", False, False)}},
        {"users": set()},
    )
    text = report.summary()
    assert "missing columns in users: email" in text
    assert "missing indexes in users" in text
