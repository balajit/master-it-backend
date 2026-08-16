"""Tests for ``FullTreeTriageReportingService`` graph traversal."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.agentic_ops.reporting.full_triage_reporting_service import (
    FullTreeTriageReportingService,
)
from learning_platform.agentic_ops.reporting.mcp_reporting_model import TraversalConfig


async def _seed_doc_chain(session: AsyncSession) -> dict[str, object]:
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
        "document_id": doc_uuid.hex,
        "chapter_id": chapter.id.hex,
        "lesson_id": lesson.id.hex,
        "page_id": page.id.hex,
        "item_id": item.id.hex,
    }


async def test_fetch_raises_before_boot_up(graph_session_factory) -> None:
    service = FullTreeTriageReportingService()
    async with graph_session_factory() as session:
        with pytest.raises(RuntimeError, match="graph has not been loaded"):
            await service.fetch_full_tree_context(
                session=session,
                start_table="lp_documents",
                start_ids=["abc"],
            )


async def test_fetch_raises_for_unknown_table(graph_service, graph_session) -> None:
    service = graph_service._full_service
    with pytest.raises(ValueError, match="does not exist in the metadata graph"):
        await service.fetch_full_tree_context(
            session=graph_session,
            start_table="no_such_table",
            start_ids=["abc"],
        )


async def test_downstream_sweep_populates_chain(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[chain["document_id"]],
    )

    assert payload["status"] == "completed"
    upstream = payload["upstream_data"]
    downstream = payload["downstream_data"]

    assert upstream["lp_documents"]["trace_status"] == "populated"
    assert upstream == {"lp_documents": upstream["lp_documents"]}
    assert downstream["lp_documents"]["trace_status"] == "populated"
    assert downstream["lp_book_chapter"]["trace_status"] == "populated"
    assert downstream["lp_book_lesson"]["trace_status"] == "populated"
    assert downstream["lp_book_page"]["trace_status"] == "populated"
    assert downstream["lp_book_item"]["trace_status"] == "populated"
    assert downstream["lp_book_item"]["row_count"] == 1


async def test_upstream_sweep_from_leaf(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_book_item",
        start_ids=[chain["item_id"]],
    )

    upstream = payload["upstream_data"]
    downstream = payload["downstream_data"]

    assert upstream["lp_book_item"]["trace_status"] == "populated"
    assert upstream["lp_book_page"]["trace_status"] == "populated"
    assert upstream["lp_book_lesson"]["trace_status"] == "populated"
    assert upstream["lp_book_chapter"]["trace_status"] == "populated"
    assert upstream["lp_documents"]["trace_status"] == "populated"
    # lp_book_item has no successors, only the start node itself is queried.
    assert set(downstream) == {"lp_book_item"}


async def test_allow_list_limits_downstream(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[chain["document_id"]],
        config=TraversalConfig(allow_list={"lp_documents", "lp_book_chapter"}),
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_book_chapter"]["trace_status"] == "populated"
    assert downstream["lp_book_lesson"]["trace_status"] == "skipped_by_config"
    # allow-list cuts the branch before its neighbors are enqueued.
    assert "lp_book_page" not in downstream


async def test_block_list_skips_tables(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[chain["document_id"]],
        config=TraversalConfig(block_list={"lp_book_page"}),
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_book_chapter"]["trace_status"] == "populated"
    assert downstream["lp_book_page"]["trace_status"] == "skipped_by_config"


async def test_max_depth_limits_traversal(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[chain["document_id"]],
        config=TraversalConfig(max_depth=0),
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_documents"]["trace_status"] == "populated"
    assert downstream["lp_book_chapter"]["trace_status"] == "skipped_by_config"


async def test_empty_start_ids_marks_empty_data(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)
    _ = chain

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[],
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_documents"]["trace_status"] == "empty_data"
    assert downstream["lp_documents"]["row_count"] == 0


async def test_default_initial_column_used(graph_service, graph_session) -> None:
    service = graph_service._full_service
    chain = await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=[chain["document_id"]],
        config=TraversalConfig(default_initial_column="id"),
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_documents"]["queried_with_column"] == "id"
    assert downstream["lp_documents"]["queried_with_values"] == [chain["document_id"]]


async def test_query_mismatch_marks_empty_data(graph_service, graph_session) -> None:
    service = graph_service._full_service
    await _seed_doc_chain(graph_session)

    payload = await service.fetch_full_tree_context(
        session=graph_session,
        start_table="lp_documents",
        start_ids=["11111111-1111-1111-1111-111111111111"],
    )

    downstream = payload["downstream_data"]
    assert downstream["lp_documents"]["trace_status"] == "empty_data"
    assert downstream["lp_documents"]["row_count"] == 0
