"""Tests for the graph-backed ``GraphReportService`` reporting contract."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.agentic_ops.contracts.mcp import ForeignKeyGap, ReportScope
from learning_platform.agentic_ops.reporting.mcp_reporting_model import (
    DataRow,
    TableData,
)
from learning_platform.agentic_ops.reporting.scope import ScopeSeed


async def _seed_doc_chain(session: AsyncSession) -> dict[str, Any]:
    """Insert one lp_documents -> chapter -> lesson -> page -> item chain."""
    from learning_platform.infrastructure.persistence.models import (
        BookChapterRow,
        BookItemRow,
        BookLessonRow,
        BookPageRow,
        CanonicalDocumentRow,
    )

    doc_uuid = uuid.uuid4()
    document = CanonicalDocumentRow(id=doc_uuid, source="uploads/test.pdf", title="Doc")
    session.add(document)
    await session.flush()

    chapter = BookChapterRow(document_id=doc_uuid, title="Chapter 1")
    session.add(chapter)
    await session.flush()

    lesson = BookLessonRow(chapter_id=chapter.id, title="Lesson 1")
    session.add(lesson)
    await session.flush()

    page = BookPageRow(lesson_id=lesson.id, page_number=1)
    session.add(page)
    await session.flush()

    item = BookItemRow(page_id=page.id, item_type="text")
    session.add(item)

    await session.commit()
    return {
        "document_id": doc_uuid,
        "document_id_hex": doc_uuid.hex,
        "chapter_id": chapter.id,
        "lesson_id": lesson.id,
        "page_id": page.id,
        "item_id": item.id,
    }


async def test_global_scope_report_full_contract(graph_service, graph_session) -> None:
    await _seed_doc_chain(graph_session)

    page = await graph_service.report_all_entries(
        scope=ReportScope(kind="global"),
        cursor=None,
        page_size=100,
        include_rows=False,
    )

    assert page.report_id == "triage-report:global"
    assert page.next_cursor is None
    assert page.missing_entry_tables == []

    tables = {table.table_name: table for table in page.tables}
    assert "lp_documents" in tables
    assert tables["lp_documents"].row_count == 1
    assert "lp_book_chapter" in tables
    assert tables["lp_book_chapter"].row_count == 1
    assert "lp_book_lesson" in tables
    assert tables["lp_book_lesson"].row_count == 1
    assert "lp_book_page" in tables
    assert tables["lp_book_page"].row_count == 1
    assert "lp_book_item" in tables
    assert tables["lp_book_item"].row_count == 1
    assert all(not table.is_expected_non_empty for table in page.tables)


async def test_global_scope_missing_entries_empty_database(graph_service, graph_session) -> None:
    _ = graph_session
    missing = await graph_service.report_missing_entries(scope=ReportScope(kind="global"))
    assert missing == []


async def test_course_scope_missing_entry_when_course_empty(graph_service, graph_session) -> None:
    _ = graph_session
    missing = await graph_service.report_missing_entries(
        scope=ReportScope(kind="course", course_id=1)
    )
    assert [entry.table_name for entry in missing] == ["lp_courses"]
    assert missing[0].severity == "warning"
    assert missing[0].expected_rule == "table_non_empty"
    assert missing[0].observed_row_count == 0


async def test_document_scope_missing_entry_when_document_empty(
    graph_service, graph_session
) -> None:
    _ = graph_session
    missing = await graph_service.report_missing_entries(
        scope=ReportScope(kind="document", document_id="missing-doc")
    )
    assert [entry.table_name for entry in missing] == ["lp_documents"]
    assert missing[0].severity == "warning"


async def test_document_scope_report_with_matching_document(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)

    page = await graph_service.report_all_entries(
        scope=ReportScope(kind="document", document_id=chain["document_id_hex"]),
        cursor=None,
        page_size=100,
        include_rows=False,
    )

    assert page.report_id == f"triage-report:document:{chain['document_id_hex']}"
    tables = {table.table_name: table for table in page.tables}
    assert tables["lp_documents"].row_count == 1
    lp_documents = next(table for table in page.tables if table.table_name == "lp_documents")
    assert lp_documents.is_expected_non_empty is True


async def test_report_all_entries_paginates_tables(graph_service, graph_session) -> None:
    await _seed_doc_chain(graph_session)

    collected: dict[str, int] = {}
    cursor: str | None = None
    page_index = 0
    while True:
        page = await graph_service.report_all_entries(
            scope=ReportScope(kind="global"),
            cursor=cursor,
            page_size=3,
            include_rows=False,
        )
        page_index += 1
        for table in page.tables:
            collected[table.table_name] = page_index
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
        assert page_index < 20

    assert len(collected) >= 5
    assert "lp_documents" in collected


async def test_report_all_entries_rejects_out_of_range_cursor(
    graph_service, graph_session
) -> None:
    await _seed_doc_chain(graph_session)
    with pytest.raises(ValueError, match="Cursor is out of range"):
        await graph_service.report_all_entries(
            scope=ReportScope(kind="global"),
            cursor="999",
            page_size=100,
            include_rows=False,
        )


async def test_report_all_entries_rejects_invalid_cursor(graph_service) -> None:
    with pytest.raises(ValueError, match="Invalid cursor"):
        await graph_service.report_all_entries(
            scope=ReportScope(kind="global"),
            cursor="abc",
            page_size=100,
            include_rows=False,
        )


async def test_report_all_entries_rejects_negative_cursor(graph_service) -> None:
    with pytest.raises(ValueError, match="Cursor must be >= 0"):
        await graph_service.report_all_entries(
            scope=ReportScope(kind="global"),
            cursor="-1",
            page_size=100,
            include_rows=False,
        )


async def test_report_all_entries_include_rows_samples(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)

    page = await graph_service.report_all_entries(
        scope=ReportScope(kind="document", document_id=chain["document_id_hex"]),
        cursor=None,
        page_size=100,
        include_rows=True,
    )

    tables = {table.table_name: table for table in page.tables}
    assert len(tables["lp_documents"].rows) == 1
    assert tables["lp_documents"].rows[0].row_data["id"] == chain["document_id_hex"]


async def test_report_table_page_rows_and_pagination(graph_service, graph_session) -> None:
    await _seed_doc_chain(graph_session)

    first = await graph_service.report_table_page(
        scope=ReportScope(kind="global"),
        table_name="lp_book_page",
        cursor=None,
        page_size=500,
    )

    assert first["table_name"] == "lp_book_page"
    assert first["row_count"] == 1
    assert first["next_cursor"] is None
    assert len(first["rows"]) == 1
    assert first["rows"][0]["row_data"]["page_number"] == 1


async def test_report_table_page_rejects_unknown_table(graph_service) -> None:
    with pytest.raises(ValueError, match="not in the reachable report scope"):
        await graph_service.report_table_page(
            scope=ReportScope(kind="global"),
            table_name="no_such_table",
            cursor=None,
            page_size=100,
        )


async def test_required_column_stats_derived_from_edges(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)
    _ = chain

    page = await graph_service.report_all_entries(
        scope=ReportScope(kind="global"),
        cursor=None,
        page_size=100,
        include_rows=False,
    )

    tables = {table.table_name: table for table in page.tables}
    chapter_stats = {
        stat.column_name: stat for stat in tables["lp_book_chapter"].required_column_stats
    }
    # document_id from the in-edge (lp_documents.id -> lp_book_chapter.document_id)
    assert "document_id" in chapter_stats
    assert chapter_stats["document_id"].required is True
    assert chapter_stats["document_id"].null_count == 0
    # id from the out-edge (lp_book_chapter.id -> lp_book_lesson.chapter_id)
    assert "id" in chapter_stats


async def test_foreign_key_gaps_detect_orphaned_child(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)
    _ = chain

    merged: dict[str, TableData] = {
        "lp_documents": TableData(
            name="lp_documents",
            trace_status="populated",
            queried_with_column="id",
            queried_with_values=[],
            row_count=1,
            data=[DataRow(row_data={"id": "aaa"})],
        ),
        "lp_book_chapter": TableData(
            name="lp_book_chapter",
            trace_status="populated",
            queried_with_column="document_id",
            queried_with_values=[],
            row_count=2,
            data=[
                DataRow(row_data={"id": "c1", "document_id": "aaa"}),
                DataRow(row_data={"id": "c2", "document_id": "orphan-000"}),
            ],
        ),
    }

    gaps = graph_service._foreign_key_gaps(
        table_name="lp_book_chapter",
        merged=merged,
    )

    assert gaps == [
        ForeignKeyGap(
            relation_name="lp_documents.id -> lp_book_chapter.document_id",
            child_table="lp_book_chapter",
            parent_table="lp_documents",
            orphan_count=1,
            sample_orphans=[{"document_id": "orphan-000"}],
        )
    ]


async def test_foreign_key_gaps_empty_for_clean_data(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)
    _ = chain

    merged: dict[str, TableData] = {
        "lp_documents": TableData(
            name="lp_documents",
            trace_status="populated",
            queried_with_column="id",
            queried_with_values=[],
            row_count=1,
            data=[DataRow(row_data={"id": "aaa"})],
        ),
        "lp_book_chapter": TableData(
            name="lp_book_chapter",
            trace_status="populated",
            queried_with_column="document_id",
            queried_with_values=[],
            row_count=1,
            data=[DataRow(row_data={"id": "c1", "document_id": "aaa"})],
        ),
    }

    gaps = graph_service._foreign_key_gaps(
        table_name="lp_book_chapter",
        merged=merged,
    )
    assert gaps == []


async def test_scope_resolver_document_seed(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)

    seeds = await graph_service._scope_resolver.resolve(
        session=graph_session,
        scope=ReportScope(kind="document", document_id=chain["document_id_hex"]),
        graph=graph_service._full_service.graph,
    )

    assert seeds == [
        ScopeSeed(
            start_table="lp_documents",
            start_column="id",
            start_ids=[chain["document_id_hex"]],
        )
    ]


async def test_scope_resolver_course_seed(graph_service, graph_session) -> None:
    seeds = await graph_service._scope_resolver.resolve(
        session=graph_session,
        scope=ReportScope(kind="course", course_id=7),
        graph=graph_service._full_service.graph,
    )

    assert seeds == [ScopeSeed(start_table="lp_courses", start_column="id", start_ids=[7])]


async def test_scope_resolver_global_seeds_root_tables(graph_service, graph_session) -> None:
    seeds = await graph_service._scope_resolver.resolve(
        session=graph_session,
        scope=ReportScope(kind="global"),
        graph=graph_service._full_service.graph,
    )

    start_tables = {seed.start_table for seed in seeds}
    # Roots have no incoming lp_ edges.
    assert "lp_documents" in start_tables
    assert "lp_courses" in start_tables
    assert "lp_document_process" in start_tables
    for seed in seeds:
        assert seed.start_column in {"id", "document_id", "abs_path"}


async def test_fetch_full_tree_context_passthrough(graph_service, graph_session) -> None:
    chain = await _seed_doc_chain(graph_session)

    payload = await graph_service.fetch_full_tree_context(
        start_table="lp_documents",
        start_ids=[chain["document_id_hex"]],
    )

    assert payload["status"] == "completed"
    assert payload["start_node"] == "lp_documents"
    assert payload["downstream_data"]["lp_book_lesson"]["row_count"] == 1
