"""Service tests: public report methods observe and report data state.

The triage agent's job is to *observe*: broken chains, orphan rows and missing
downstream tables must surface in the reports as data, not as exceptions or
silently.  No test here enforces that the database is consistent.
"""

from __future__ import annotations

import uuid

import pytest

from learning_platform.agentic_ops.contracts.mcp import ReportScope
from learning_platform.agentic_ops.reporting.service import TriageReportService
from tests.unit._report_helpers import (
    seed_lp_doc_chain,
    seed_partial_lp_doc,
)


def _global() -> ReportScope:
    return ReportScope(kind="global")


def _document(document_id: str) -> ReportScope:
    return ReportScope(kind="document", document_id=document_id)


@pytest.fixture
async def service(report_service: TriageReportService) -> TriageReportService:
    return report_service


async def test_report_all_entries_global_full_contract(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)

    page = await service.report_all_entries(
        scope=_global(), cursor=None, page_size=500, include_rows=False
    )
    assert page.report_id == "triage-report:global"
    assert page.next_cursor is None
    assert [t.table_name for t in page.tables] == [
        "documents",
        "course_documents",
        "courses",
        "units",
        "sections",
        "lessons",
        "course_enrollments",
        "lp_documents",
        "lp_document_process",
        "lp_book_process",
        "lp_book_chapter",
        "lp_book_lesson",
        "lp_book_page",
        "lp_book_item",
    ] + [
        name
        for name in service._table_order
        if name
        not in {
            "documents",
            "course_documents",
            "courses",
            "units",
            "sections",
            "lessons",
            "course_enrollments",
            "lp_documents",
            "lp_document_process",
            "lp_book_process",
            "lp_book_chapter",
            "lp_book_lesson",
            "lp_book_page",
            "lp_book_item",
        }
    ]

    by_name = {t.table_name: t for t in page.tables}
    assert by_name["lp_documents"].row_count == 1
    assert by_name["course_documents"].is_expected_non_empty is True
    # the weak-FK hole in the data is reported as a gap, not hidden
    book_process = by_name["lp_book_process"]
    assert any(g.orphan_count == 1 for g in book_process.foreign_key_gaps)


async def test_report_all_entries_paginates_over_all_tables(service) -> None:
    page1 = await service.report_all_entries(
        scope=_global(), cursor=None, page_size=14, include_rows=False
    )
    assert len(page1.tables) == 14
    assert page1.next_cursor == "1"
    page2 = await service.report_all_entries(
        scope=_global(), cursor="1", page_size=14, include_rows=False
    )
    assert len(page2.tables) == 14
    assert page2.next_cursor == "2"
    page3 = await service.report_all_entries(
        scope=_global(), cursor="2", page_size=14, include_rows=False
    )
    assert len(page3.tables) == 9
    assert page3.next_cursor is None


async def test_report_all_entries_rejects_bad_cursor(service) -> None:
    with pytest.raises(ValueError):
        await service.report_all_entries(
            scope=_global(), cursor="999", page_size=14, include_rows=False
        )
    with pytest.raises(ValueError):
        await service.report_all_entries(
            scope=_global(), cursor="-1", page_size=14, include_rows=False
        )


async def test_report_blocks_study_plan_bundle(service) -> None:
    bundle = ["pipeline", "book", "study_plan", "content", "agent_outputs"]
    page = await service.report_blocks(scope=_global(), block_names=bundle)
    assert page.next_cursor is None
    names = {t.table_name for t in page.tables}
    assert names == {n for b in bundle for n in service._world.blocks[b].table_names}
    assert "lp_agent_flashcards" in names
    assert "documents" not in names  # legacy block not part of study-plan bundle


async def test_report_blocks_unknown_block_raises(service) -> None:
    with pytest.raises(ValueError):
        await service.report_blocks(scope=_global(), block_names=["nope"])


async def test_document_scope_resolves_via_storage_path(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        from tests.unit._report_helpers import seed_legacy_course

        await seed_legacy_course(session)
        await seed_lp_doc_chain(session)

    page = await service.report_all_entries(
        scope=_document("1"), cursor=None, page_size=500, include_rows=False
    )
    assert page.report_id == "triage-report:document:1"
    by_name = {t.table_name: t for t in page.tables}
    assert by_name["lp_documents"].row_count == 1
    assert by_name["lp_document_process"].row_count == 1
    assert by_name["lp_agent_flashcards"].row_count == 1
    missing = {m.table_name: m for m in page.missing_entry_tables}
    assert "lp_documents" not in missing
    # downstream book tables did get produced, so they are not reported missing
    assert "lp_book_lesson" not in missing


async def test_document_scope_reports_partial_production_as_missing(
    service, report_session_factory
) -> None:
    async with report_session_factory() as session:
        from tests.unit._report_helpers import seed_legacy_course

        await seed_legacy_course(session)
        await seed_partial_lp_doc(session)

    page = await service.report_all_entries(
        scope=_document("1"), cursor=None, page_size=500, include_rows=False
    )
    by_name = {t.table_name: t for t in page.tables}
    assert by_name["lp_documents"].row_count == 1
    # lp book/agent tables have no non-empty rule of their own — the hole is
    # surfaced by walking the dependency chain, not by missing-entry flags.
    report = await service.report_dependency_chain(
        scope=_document("1"), table_name="lp_agent_flashcards"
    )
    assert "lp_book_chapter" in report.broken
    assert "lp_book_lesson" in report.broken
    assert "lp_agent_flashcards" in report.broken
    assert report.chain[0].table_name == "lp_document_process"
    assert report.chain[0].status == "ok"


async def test_document_scope_uuid_fallback(service, report_session_factory) -> None:
    # No legacy `documents` row: resolution falls back to treating the
    # document_id as a UUID and matching lp_documents.id directly.
    doc_uuid = str(uuid.uuid4())
    async with report_session_factory() as session:
        from learning_platform.infrastructure.persistence.models import CanonicalDocumentRow

        session.add(
            CanonicalDocumentRow(id=uuid.UUID(doc_uuid), source="uploads/x.pdf", title="X")
        )
        await session.commit()

    page = await service.report_all_entries(
        scope=_document(doc_uuid), cursor=None, page_size=500, include_rows=False
    )
    by_name = {t.table_name: t for t in page.tables}
    assert by_name["lp_documents"].row_count == 1


async def test_report_table_page_rows_and_pagination(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        from learning_platform.infrastructure.persistence.models import BookItemRow

        seeded = await seed_lp_doc_chain(session)
        for extra in ("text", "heading"):
            session.add(
                BookItemRow(
                    page_id=seeded["page"].id,
                    item_type=extra,
                    content_json={"value": extra},
                )
            )
        await session.commit()

    page1 = await service.report_table_page(
        scope=_global(), table_name="lp_book_item", cursor=None, page_size=2
    )
    assert page1["row_count"] == 3
    assert len(page1["rows"]) == 2
    assert page1["next_cursor"] == "2"
    page2 = await service.report_table_page(
        scope=_global(), table_name="lp_book_item", cursor="2", page_size=2
    )
    assert len(page2["rows"]) == 1
    assert page2["next_cursor"] is None


async def test_report_table_page_legacy_junction_table(service, report_session_factory) -> None:
    from tests.unit._report_helpers import seed_legacy_course

    async with report_session_factory() as session:
        await seed_legacy_course(session)

    page = await service.report_table_page(
        scope=_global(), table_name="course_documents", cursor=None, page_size=10
    )
    assert page["row_count"] == 1
    row_data = page["rows"][0]["row_data"]
    assert "id" not in row_data
    assert row_data["document_id"] == "1"
    assert row_data["course_id"] == 10

    scoped = await service.report_table_page(
        scope=ReportScope(kind="course", course_id=10),
        table_name="course_documents",
        cursor=None,
        page_size=10,
    )
    assert scoped["row_count"] == 1


async def test_report_table_page_omits_binary_columns(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)

    page = await service.report_table_page(
        scope=_global(), table_name="lp_document_images", cursor=None, page_size=10
    )
    assert page["row_count"] == 1
    assert "image_data" not in page["rows"][0]


async def test_report_table_page_unknown_table_raises(service) -> None:
    with pytest.raises(ValueError):
        await service.report_table_page(
            scope=_global(), table_name="nope", cursor=None, page_size=10
        )


async def test_report_missing_entries_document_scope(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        from tests.unit._report_helpers import seed_legacy_document

        await seed_legacy_document(session)
        await seed_partial_lp_doc(session)

    missing = await service.report_missing_entries(scope=_document("1"))
    by_name = {m.table_name: m for m in missing}
    # the hole: document is mapped to a course but no units/sections/lessons
    assert "units" in by_name
    assert "sections" in by_name
    assert "lessons" in by_name
    assert by_name["lessons"].severity == "warning"
    assert "lp_documents" not in by_name
    assert "course_documents" not in by_name


async def test_report_dependency_chain_healthy(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)

    report = await service.report_dependency_chain(
        scope=_global(), table_name="lp_agent_flashcards"
    )
    assert report.target_table == "lp_agent_flashcards"
    assert report.chain[0].table_name == "lp_document_process"
    assert report.chain[-1].table_name == "lp_agent_flashcards"
    assert all(node.status == "ok" for node in report.chain)
    assert report.broken == []


async def test_report_dependency_chain_flags_broken_link(service, report_session_factory) -> None:
    async with report_session_factory() as session:
        await seed_partial_lp_doc(session)

    report = await service.report_dependency_chain(
        scope=_global(), table_name="lp_agent_flashcards"
    )
    assert report.chain[0].status == "ok"  # lp_document_process exists
    assert "lp_book_chapter" in report.broken
    assert "lp_book_lesson" in report.broken
    assert "lp_agent_flashcards" in report.broken
    assert set(report.broken) <= {n.table_name for n in report.chain}
