"""Tests for course endpoints including the study plan API."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx
import pytest
from httpx import ASGITransport

# Ensure src/ is on sys.path
_src_dir: str = str(Path(__file__).resolve().parent.parent)
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)


@pytest.fixture()
def app():
    from main import app as _app

    return _app


@pytest.fixture()
def mock_user() -> dict[str, Any]:
    return {
        "id": 1,
        "email": "test@example.com",
        "name": "Test User",
        "picture_url": "",
        "phone": "",
        "auth_provider": "local",
        "roles": ["Student"],
        "permissions": ["course:browse"],
    }


class TestCourseStudyPlan:
    """Tests for GET /api/courses/{course_id}/study-plan."""

    def _mock_deps(self, app, mock_user):
        """Override auth dependency to return a fake user."""
        from auth import get_current_user

        app.dependency_overrides[get_current_user] = lambda: mock_user

    def test_study_plan_course_not_found(self, app, mock_user):
        self._mock_deps(app, mock_user)

        async def _run():
            with patch(
                "routers.courses.get_course", new_callable=AsyncMock, return_value=None
            ):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/999/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Course not found"

    def test_study_plan_course_with_no_documents(self, app, mock_user):
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
            ):
                mock_get_course.return_value = {
                    "id": 1,
                    "title": "Test Course",
                    "description": "A test course",
                    "number_of_credits": 3,
                    "difficulty": "beginner",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = []

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/1/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        data = resp.json()
        assert data["course_id"] == 1
        assert data["course_title"] == "Test Course"
        assert data["documents"] == []
        assert data["chapters"] == []

    def test_study_plan_course_with_documents_no_book_returns_empty_chapters(
        self, app, mock_user
    ):
        """Documents without assembled books are skipped from response."""
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch(
                    "routers.courses._fetch_book_chapters", new_callable=AsyncMock
                ) as mock_fetch,
            ):
                mock_get_course.return_value = {
                    "id": 2,
                    "title": "Physics",
                    "description": "",
                    "number_of_credits": 3,
                    "difficulty": "advanced",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-1",
                        "filename": "a.pdf",
                        "storage_path": "/tmp/a.pdf",
                        "content_type": "",
                        "size_bytes": 0,
                        "created_at": "",
                    },
                    {
                        "id": "doc-2",
                        "filename": "b.pdf",
                        "storage_path": "/tmp/b.pdf",
                        "content_type": "",
                        "size_bytes": 0,
                        "created_at": "",
                    },
                ]
                # _fetch_book_chapters returns [] when no book exists
                mock_fetch.return_value = []

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/2/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        data = resp.json()
        assert data["course_id"] == 2
        assert data["course_title"] == "Physics"
        assert len(data["documents"]) == 2
        assert data["documents"][0]["document_id"] == "doc-1"
        assert data["documents"][0]["document_name"] == "a.pdf"
        assert data["documents"][0]["chapters"] == []
        assert data["documents"][1]["document_id"] == "doc-2"
        assert data["documents"][1]["document_name"] == "b.pdf"
        assert data["documents"][1]["chapters"] == []
        assert data["chapters"] == []

    def test_study_plan_course_with_chapters(self, app, mock_user):
        """Documents processed into chapters — verify chapter structure is returned."""
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch(
                    "routers.courses._fetch_book_chapters", new_callable=AsyncMock
                ) as mock_fetch,
            ):
                mock_get_course.return_value = {
                    "id": 1,
                    "title": "ML Course",
                    "description": "Machine Learning",
                    "number_of_credits": 4,
                    "difficulty": "intermediate",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-abc",
                        "filename": "notes.pdf",
                        "storage_path": "/tmp/notes.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                        "created_at": "2026-01-01T00:00:00",
                    }
                ]

                from schemas import Chapter, Lesson, Page

                with patch(
                    "routers.courses.lp_doc_uuid_from_storage_path",
                    return_value=UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed"),
                ):
                    chapter = Chapter(
                        id="ch-001",
                        title="Chapter 1: Intro",
                        order=0,
                        unit_id=10,
                        lessons=[
                            Lesson(
                                id="l-001",
                                title="What is ML?",
                                order=0,
                                lesson_id=42,
                                unit_id=10,
                                pages=[
                                    Page(id="p-001", page_number=1, order=0, items=[])
                                ],
                            )
                        ],
                    )
                    mock_fetch.return_value = [chapter]

                    async with httpx.AsyncClient(
                        transport=ASGITransport(app=app), base_url="http://test"
                    ) as client:
                        return await client.get("/api/courses/1/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        data = resp.json()
        assert data["course_id"] == 1
        assert data["course_title"] == "ML Course"
        assert len(data["documents"]) == 1
        assert data["documents"][0]["document_id"] == "doc-abc"
        assert data["documents"][0]["document_name"] == "notes.pdf"
        assert len(data["documents"][0]["chapters"]) == 1
        assert len(data["chapters"]) == 1
        ch = data["chapters"][0]
        assert ch["id"] == "ch-001"
        assert ch["title"] == "Chapter 1: Intro"
        assert ch["unit_id"] == 10
        assert len(ch["lessons"]) == 1
        lesson = ch["lessons"][0]
        assert lesson["id"] == "l-001"
        assert lesson["lesson_id"] == 42
        assert len(lesson["pages"]) == 1

    def test_study_plan_uses_course_scoped_plan_lesson_mapping(self, app, mock_user):
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch("routers.courses.lp_doc_uuid_from_storage_path") as mock_lp_uuid,
                patch(
                    "routers.courses.get_lessons_by_plan_ids_for_course",
                    new_callable=AsyncMock,
                ) as mock_get_by_course,
                patch(
                    "routers.courses.get_lessons_by_titles_for_course",
                    new_callable=AsyncMock,
                    return_value=[],
                ),
                patch(
                    "routers.courses.get_sections_by_ids", new_callable=AsyncMock
                ) as mock_sections,
                patch(
                    "learning_platform.infrastructure.persistence.repositories.book.BookRepository.find_by_document",
                    new_callable=AsyncMock,
                ) as mock_find_book,
                patch(
                    "learning_platform.infrastructure.persistence.repositories.learning_unit.LearningUnitRepository.find_by_document",
                    new_callable=AsyncMock,
                ) as mock_find_units,
            ):
                mock_get_course.return_value = {
                    "id": 9,
                    "title": "Scoped Course",
                    "description": "",
                    "number_of_credits": 3,
                    "difficulty": "beginner",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-scope",
                        "filename": "scope.pdf",
                        "storage_path": "/tmp/scope.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                        "created_at": "2026-01-01T00:00:00",
                    }
                ]
                mock_lp_uuid.return_value = UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed")

                from learning_platform.models.book import (
                    BookChapter,
                    BookLesson,
                    CanonicalBook,
                )

                lp_lesson_uuid = UUID("11111111-2222-3333-4444-555555555555")
                book = CanonicalBook(
                    document_id=UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed"),
                    chapters=[
                        BookChapter(
                            title="Scoped Chapter",
                            lessons=[
                                BookLesson(
                                    title="Scoped Lesson", unit_id=lp_lesson_uuid
                                )
                            ],
                        )
                    ],
                )
                mock_find_book.return_value = book
                mock_find_units.return_value = []

                mock_get_by_course.return_value = [
                    {"id": 123, "plan_lesson_id": str(lp_lesson_uuid), "section_id": 77}
                ]
                mock_sections.return_value = [{"id": 77, "unit_id": 5}]

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get(
                        "/api/courses/9/study-plan"
                    ), mock_get_by_course

        resp, mock_get_by_course = asyncio.run(_run())
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["chapters"][0]["lessons"][0]["lesson_id"] == 123
        mock_get_by_course.assert_awaited_once()
        assert len(mock_get_by_course.await_args_list) == 1
        assert mock_get_by_course.await_args_list[0].args[0] == 9

    def test_study_plan_falls_back_to_title_mapping_when_plan_ids_miss(
        self, app, mock_user
    ):
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch("routers.courses.lp_doc_uuid_from_storage_path") as mock_lp_uuid,
                patch(
                    "routers.courses.get_lessons_by_plan_ids_for_course",
                    new_callable=AsyncMock,
                ) as mock_get_by_course,
                patch(
                    "routers.courses.get_lessons_by_titles_for_course",
                    new_callable=AsyncMock,
                ) as mock_get_by_title,
                patch(
                    "routers.courses.get_sections_by_ids", new_callable=AsyncMock
                ) as mock_sections,
                patch(
                    "learning_platform.infrastructure.persistence.repositories.book.BookRepository.find_by_document",
                    new_callable=AsyncMock,
                ) as mock_find_book,
                patch(
                    "learning_platform.infrastructure.persistence.repositories.learning_unit.LearningUnitRepository.find_by_document",
                    new_callable=AsyncMock,
                ) as mock_find_units,
            ):
                mock_get_course.return_value = {
                    "id": 10,
                    "title": "Fallback Course",
                    "description": "",
                    "number_of_credits": 3,
                    "difficulty": "beginner",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-fallback",
                        "filename": "fallback.pdf",
                        "storage_path": "/tmp/fallback.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                        "created_at": "2026-01-01T00:00:00",
                    }
                ]
                mock_lp_uuid.return_value = UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed")

                from learning_platform.models.book import (
                    BookChapter,
                    BookLesson,
                    CanonicalBook,
                )
                from learning_platform.models.learning_unit import (
                    LearningUnit,
                    UnitType,
                )

                lp_unit_uuid = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
                book = CanonicalBook(
                    document_id=UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed"),
                    chapters=[
                        BookChapter(
                            title="Fallback Chapter",
                            lessons=[
                                BookLesson(title="Lesson 1", unit_id=lp_unit_uuid)
                            ],
                        )
                    ],
                )
                mock_find_book.return_value = book
                mock_find_units.return_value = [
                    LearningUnit(
                        id=lp_unit_uuid,
                        unit_type=UnitType.LESSON,
                        title="Section 1.1 The Stories of Two Chemicals",
                    )
                ]

                # Simulate missing plan_lesson_id mapping for this lesson.
                mock_get_by_course.return_value = []
                # Fallback uses lesson/unit titles within the same course.
                mock_get_by_title.return_value = [
                    {
                        "id": 714,
                        "title": "Section 1.1 The Stories of Two Chemicals",
                        "section_id": 1396,
                        "display_order": 1,
                        "plan_lesson_id": "574107af-d4fd-43c7-ac56-a1bf28eccf74",
                    }
                ]
                mock_sections.return_value = [{"id": 1396, "unit_id": 1675}]

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/10/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        payload = resp.json()
        lesson = payload["chapters"][0]["lessons"][0]
        assert lesson["lesson_id"] == 714
        assert lesson["unit_id"] == 1675

    def test_study_plan_incomplete_documents_are_skipped(self, app, mock_user):
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch("routers.courses.lp_doc_uuid_from_storage_path") as mock_lp_uuid,
                patch(
                    "routers.courses._fetch_book_chapters", new_callable=AsyncMock
                ) as mock_fetch,
            ):
                mock_get_course.return_value = {
                    "id": 2,
                    "title": "Chemistry",
                    "description": "",
                    "number_of_credits": 4,
                    "difficulty": "intermediate",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-1",
                        "filename": "chem.pdf",
                        "storage_path": "/tmp/chem.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                        "created_at": "2026-01-01T00:00:00",
                    }
                ]
                mock_lp_uuid.return_value = UUID("7f3cf7e4-1126-f240-09dc-afb0fd3eafed")
                mock_fetch.return_value = []

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/2/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        body = resp.json()
        assert body["course_id"] == 2
        assert body["course_title"] == "Chemistry"
        assert len(body["documents"]) == 1
        assert body["documents"][0]["document_id"] == "doc-1"
        assert body["documents"][0]["document_name"] == "chem.pdf"
        assert body["documents"][0]["chapters"] == []
        assert body["chapters"] == []

    def test_study_plan_mixed_docs_returns_available_chapters(self, app, mock_user):
        self._mock_deps(app, mock_user)

        async def _run():
            with (
                patch(
                    "routers.courses.get_course", new_callable=AsyncMock
                ) as mock_get_course,
                patch(
                    "routers.courses.get_documents_by_course", new_callable=AsyncMock
                ) as mock_get_docs,
                patch("routers.courses.lp_doc_uuid_from_storage_path") as mock_lp_uuid,
                patch(
                    "routers.courses._fetch_book_chapters", new_callable=AsyncMock
                ) as mock_fetch,
            ):
                mock_get_course.return_value = {
                    "id": 4,
                    "title": "Biology",
                    "description": "",
                    "number_of_credits": 4,
                    "difficulty": "intermediate",
                    "status": "OPEN",
                    "owner_id": 1,
                    "created_at": "2026-01-01T00:00:00",
                    "updated_at": "2026-01-01T00:00:00",
                }
                mock_get_docs.return_value = [
                    {
                        "id": "doc-1",
                        "filename": "bio-main.pdf",
                        "storage_path": "/tmp/bio-main.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                        "created_at": "2026-01-01T00:00:00",
                    },
                    {
                        "id": "doc-2",
                        "filename": "bio-handout.docx",
                        "storage_path": "/tmp/bio-handout.docx",
                        "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "size_bytes": 2048,
                        "created_at": "2026-01-02T00:00:00",
                    },
                ]
                mock_lp_uuid.side_effect = [UUID(int=1), UUID(int=2)]

                from schemas import Chapter

                mock_fetch.side_effect = [
                    [Chapter(id="ch-1", title="Cell Biology", order=0, lessons=[])],
                    [],
                ]

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.get("/api/courses/4/study-plan")

        resp = asyncio.run(_run())
        assert resp.status_code == 200
        body = resp.json()
        assert body["course_id"] == 4
        assert body["course_title"] == "Biology"
        assert len(body["documents"]) == 2
        assert body["documents"][0]["document_id"] == "doc-1"
        assert body["documents"][0]["document_name"] == "bio-main.pdf"
        assert len(body["documents"][0]["chapters"]) == 1
        assert body["documents"][1]["document_id"] == "doc-2"
        assert body["documents"][1]["document_name"] == "bio-handout.docx"
        assert body["documents"][1]["chapters"] == []
        assert len(body["chapters"]) == 1
        assert body["chapters"][0]["title"] == "Cell Biology"

    def test_form_area_item_schema_accepts_display_hint(self) -> None:
        from schemas import FormAreaItem

        item = FormAreaItem(
            id="item-1",
            items=["bank", "words"],
            metadata={"display_hint": "word_bank", "semantic_node_type": "form_area"},
        )

        payload = item.model_dump(mode="json")
        assert payload["type"] == "form_area"
        assert payload["items"] == ["bank", "words"]
        assert payload["metadata"]["display_hint"] == "word_bank"

    def test_content_item_union_accepts_form_area(self) -> None:
        from pydantic import TypeAdapter

        from schemas import ContentItem

        adapter = TypeAdapter(ContentItem)
        parsed = adapter.validate_python(
            {
                "type": "form_area",
                "id": "item-2",
                "order": 1,
                "items": ["A", "B", "C"],
                "metadata": {"display_hint": "answer_box"},
            }
        )

        assert parsed.type == "form_area"
        assert parsed.items == ["A", "B", "C"]


class TestAddCourse:
    """Tests for POST /api/courses."""

    def _mock_deps(self, app, mock_user):
        from auth import get_current_user

        app.dependency_overrides[get_current_user] = lambda: mock_user

    def test_add_course_posts_book_shelf(self, app, mock_user):
        from routers import courses as courses_router

        self._mock_deps(app, mock_user)

        captured: dict[str, Any] = {}

        async def _fake_create_lp_course(**kwargs: Any) -> None:
            captured["course_id"] = kwargs.get("course_id")
            captured["title"] = kwargs.get("title")

        async def _run():
            with (
                patch(
                    "routers.courses.create_course",
                    new_callable=AsyncMock,
                    return_value=42,
                ),
                patch.object(
                    courses_router,
                    "_create_lp_course",
                    side_effect=_fake_create_lp_course,
                ),
            ):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.post(
                        "/api/courses",
                        json={
                            "title": "Organic Chemistry",
                            "description": "Intro to organic chemistry",
                            "number_of_credits": 3,
                            "difficulty": "intermediate",
                            "status": "OPEN",
                        },
                    )

        resp = asyncio.run(_run())
        assert resp.status_code == 201
        body = resp.json()
        assert body["id"] == 42
        assert body["title"] == "Organic Chemistry"
        assert captured == {
            "course_id": 42,
            "title": "Organic Chemistry",
        }

    def test_add_course_survives_book_shelf_failure(self, app, mock_user):
        from routers import courses as courses_router

        self._mock_deps(app, mock_user)

        async def _boom(*args, **kwargs):
            raise RuntimeError("lp unavailable")

        async def _run():
            with (
                patch(
                    "routers.courses.create_course",
                    new_callable=AsyncMock,
                    return_value=43,
                ),
                patch.object(
                    courses_router,
                    "_create_lp_course",
                    side_effect=_boom,
                ),
            ):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.post(
                        "/api/courses",
                        json={
                            "title": "Biochemistry",
                            "description": "Intro to biochemistry",
                            "number_of_credits": 3,
                            "difficulty": "intermediate",
                            "status": "OPEN",
                        },
                    )

        resp = asyncio.run(_run())
        assert resp.status_code == 201
        assert resp.json()["id"] == 43

    def test_create_book_shelf_writes_row_directly(self) -> None:
        from learning_platform.infrastructure.persistence.models.book import (
            BookShelfRow,
        )

        from database.repositories.courses import course_id_to_uuid
        from routers import courses as courses_router

        added: list[Any] = []

        class _FakeSession:
            def __init__(self) -> None:
                self.committed: bool = False

            def add(self, row: Any) -> None:
                added.append(row)

            async def commit(self) -> None:
                self.committed = True

        class _FakeSessionCtx:
            def __init__(self, session: _FakeSession) -> None:
                self._session = session

            async def __aenter__(self) -> _FakeSession:
                return self._session

            async def __aexit__(self, *args: Any) -> None:
                return None

        fake_session = _FakeSession()

        def _fake_session_factory() -> _FakeSessionCtx:
            return _FakeSessionCtx(fake_session)

        async def _run():
            with patch(
                "learning_platform.api.deps.get_session_factory",
                return_value=_fake_session_factory,
            ):
                await courses_router._create_book_shelf(
                    course_id=42, title="Organic Chemistry"
                )

        asyncio.run(_run())

        assert len(added) == 1
        row = added[0]
        assert isinstance(row, BookShelfRow)
        assert row.name == "Organic Chemistry"
        assert row.course_id == course_id_to_uuid(42)
        assert fake_session.committed is True

    def test_course_id_to_uuid_matches_migration_transform(self) -> None:
        from database.repositories.courses import course_id_to_uuid

        assert str(course_id_to_uuid(1)) == "00000000-0000-0000-0000-000000000001"
        assert str(course_id_to_uuid(42)) == "00000000-0000-0000-0000-000000000042"

    def test_create_lp_course_writes_both_rows_in_one_transaction(self) -> None:
        from learning_platform.infrastructure.persistence.models.book import BookShelfRow
        from learning_platform.infrastructure.persistence.models.course import CourseRow

        from database.repositories.courses import course_id_to_uuid
        from routers import courses as courses_router

        added: list[Any] = []
        entered = [0]
        committed = [0]

        class _FakeSession:
            def add(self, row: Any) -> None:
                added.append(row)

            async def commit(self) -> None:
                committed[0] += 1

        class _FakeCtx:
            def __init__(self, s: _FakeSession) -> None:
                self._s = s

            async def __aenter__(self) -> _FakeSession:
                entered[0] += 1
                return self._s

            async def __aexit__(self, *args: Any) -> None:
                return None

        fake = _FakeSession()

        def _factory() -> _FakeCtx:
            return _FakeCtx(fake)

        async def _run():
            with patch(
                "learning_platform.api.deps.get_session_factory",
                return_value=_factory,
            ):
                await courses_router._create_lp_course(
                    course_id=42,
                    title="T",
                    description="D",
                    number_of_credits=3,
                    difficulty="beginner",
                    status="OPEN",
                    owner_id=1,
                )

        asyncio.run(_run())

        assert entered[0] == 1
        assert committed[0] == 1
        assert len(added) == 2
        assert isinstance(added[0], CourseRow)
        assert isinstance(added[1], BookShelfRow)
        assert added[0].id == course_id_to_uuid(42)
        assert added[1].course_id == added[0].id
        assert added[1].course_id is added[0].id
        assert added[0].title == "T"
        assert added[0].description == "D"
        assert added[0].number_of_credits == 3
        assert added[1].name == "T"

    def test_create_lp_course_best_effort_does_not_raise(self) -> None:
        from routers import courses as courses_router

        class _FakeSession:
            def add(self, row: Any) -> None:
                pass

            async def commit(self) -> None:
                raise RuntimeError("commit boom")

        class _FakeCtx:
            def __init__(self, s: _FakeSession) -> None:
                self._s = s

            async def __aenter__(self) -> _FakeSession:
                return self._s

            async def __aexit__(self, *args: Any) -> None:
                return None

        def _factory() -> _FakeCtx:
            return _FakeCtx(_FakeSession())

        async def _run():
            with patch(
                "learning_platform.api.deps.get_session_factory",
                return_value=_factory,
            ):
                await courses_router._create_lp_course(
                    course_id=99,
                    title="X",
                    description="",
                    number_of_credits=0,
                    difficulty="beginner",
                    status="OPEN",
                    owner_id=1,
                )

        # Should not propagate
        asyncio.run(_run())

    def test_add_course_posts_lp_course(self, app, mock_user):
        from routers import courses as courses_router

        self._mock_deps(app, mock_user)

        captured: dict[str, Any] = {}

        async def _fake_create_lp_course(**kwargs: Any) -> None:
            captured.update(kwargs)

        async def _run():
            with (
                patch(
                    "routers.courses.create_course",
                    new_callable=AsyncMock,
                    return_value=99,
                ),
                patch.object(
                    courses_router,
                    "_create_lp_course",
                    side_effect=_fake_create_lp_course,
                ),
            ):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.post(
                        "/api/courses",
                        json={
                            "title": "Physics 101",
                            "description": "Intro",
                            "number_of_credits": 4,
                            "difficulty": "beginner",
                            "status": "OPEN",
                        },
                    )

        resp = asyncio.run(_run())
        assert resp.status_code == 201
        assert resp.json()["id"] == 99
        assert captured["course_id"] == 99
        assert captured["title"] == "Physics 101"
        assert captured["description"] == "Intro"
        assert captured["number_of_credits"] == 4

    def test_add_course_survives_lp_course_failure(self, app, mock_user):
        from routers import courses as courses_router

        self._mock_deps(app, mock_user)

        async def _boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("lp unavailable")

        async def _run():
            with (
                patch(
                    "routers.courses.create_course",
                    new_callable=AsyncMock,
                    return_value=100,
                ),
                patch.object(courses_router, "_create_lp_course", side_effect=_boom),
            ):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    return await client.post(
                        "/api/courses",
                        json={
                            "title": "Biology 101",
                            "description": "Intro",
                            "number_of_credits": 3,
                            "difficulty": "beginner",
                            "status": "OPEN",
                        },
                    )

        resp = asyncio.run(_run())
        assert resp.status_code == 201
        assert resp.json()["id"] == 100
