"""Course-legacy reporting block (host-app tables without ORM models).

These tables live in the host application's legacy schema and are queried
directly.  ``documents`` and ``courses`` are chain roots.
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ExpectedNonEmpty,
    ScopeAnchor,
    TableSpec,
    fk_link,
)

TABLES: list[TableSpec] = [
    TableSpec(
        name="documents",
        is_root=True,
        required_columns=["storage_path", "filename"],
        expected_non_empty={
            "global": ExpectedNonEmpty(
                severity="warning",
                reason="documents should contain at least one uploaded document",
                related_tables=["course_documents", "courses"],
            )
        },
    ),
    TableSpec(
        name="courses",
        is_root=True,
    ),
    TableSpec(
        name="course_documents",
        is_junction=True,
        links=[
            fk_link(
                "course_documents.document_id->documents.id",
                "course_documents",
                "documents",
                "document_id",
            ),
            fk_link(
                "course_documents.course_id->courses.id",
                "course_documents",
                "courses",
                "course_id",
            ),
        ],
        expected_non_empty={
            "global": ExpectedNonEmpty(
                severity="error",
                reason="course_documents should map documents to at least one course",
                related_tables=["documents", "courses"],
            ),
            "course": ExpectedNonEmpty(
                severity="error",
                reason="course_documents should map documents to at least one course",
                related_tables=["documents", "courses"],
            ),
            "document": ExpectedNonEmpty(
                severity="error",
                reason="course_documents should map documents to at least one course",
                related_tables=["documents", "courses"],
            ),
        },
    ),
    TableSpec(
        name="units",
        links=[
            fk_link("units.course_id->courses.id", "units", "courses", "course_id"),
        ],
        expected_non_empty={
            "course": ExpectedNonEmpty(
                severity="warning",
                reason="units should exist for scoped course/document",
                related_tables=["sections", "lessons"],
            ),
            "document": ExpectedNonEmpty(
                severity="warning",
                reason="units should exist for scoped course/document",
                related_tables=["sections", "lessons"],
            ),
        },
    ),
    TableSpec(
        name="sections",
        links=[
            fk_link("sections.unit_id->units.id", "sections", "units", "unit_id"),
        ],
        expected_non_empty={
            "course": ExpectedNonEmpty(
                severity="warning",
                reason="sections should exist for scoped course/document",
                related_tables=["units", "lessons"],
            ),
            "document": ExpectedNonEmpty(
                severity="warning",
                reason="sections should exist for scoped course/document",
                related_tables=["units", "lessons"],
            ),
        },
    ),
    TableSpec(
        name="lessons",
        links=[
            fk_link("lessons.section_id->sections.id", "lessons", "sections", "section_id"),
        ],
        required_columns=["title", "plan_lesson_id"],
        expected_non_empty={
            "course": ExpectedNonEmpty(
                severity="warning",
                reason="lessons should exist for scoped course/document",
                related_tables=["sections"],
            ),
            "document": ExpectedNonEmpty(
                severity="warning",
                reason="lessons should exist for scoped course/document",
                related_tables=["sections"],
            ),
        },
    ),
    TableSpec(
        name="course_enrollments",
        links=[
            fk_link(
                "course_enrollments.course_id->courses.id",
                "course_enrollments",
                "courses",
                "course_id",
            ),
        ],
    ),
]

ANCHORS = {
    "global": ScopeAnchor(table=None, predicate="1=1"),
    "course": ScopeAnchor(
        table="courses",
        predicate="courses.id = :course_id",
        params=["course_id"],
    ),
    "document": ScopeAnchor(
        table="documents",
        predicate="documents.id = :document_id",
        params=["document_id"],
    ),
}

BLOCK = BlockSpec(
    name="course_legacy",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
