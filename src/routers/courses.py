"""Course endpoints — CRUD and book-structured study plan."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError

from auth import get_current_user
from authorization import (
    require_course_access,
    require_course_manager,
    require_instructor_or_admin,
)
from database import (
    create_course,
    delete_course,
    get_course,
    get_documents_by_course,
    list_courses,
    update_course_provisioning,
)
from database.repositories.courses import course_id_to_uuid
from database.repositories.learning import (
    get_lessons_by_plan_ids_for_course,
    get_sections_by_ids,
)
from schemas import (
    BookInfo,
    BookshelfResponse,
    Chapter,
    Course,
    CourseCreate,
    CourseStudyPlanDocument,
    CourseStudyPlanResponse,
    Lesson,
    Page,
)
from services.lp_results import lp_doc_uuid_from_storage_path

router: APIRouter = APIRouter(prefix="/api", tags=["courses"])
logger: logging.Logger = logging.getLogger(__name__)


@router.get("/courses", response_model=list[Course])
async def get_courses(
    user: dict[str, Any] = Depends(get_current_user),
) -> list[Course]:
    rows = await list_courses()
    return [Course(**r) for r in rows]


@router.post("/courses", status_code=201, response_model=Course)
async def add_course(
    course: CourseCreate, user: dict[str, Any] = Depends(get_current_user)
) -> Course:
    require_instructor_or_admin(user)
    logger.info(
        "Creating course '%s' by user %s (%s)",
        course.title,
        user["id"],
        user["email"],
    )
    course_id: int
    try:
        course_id = await create_course(
            title=course.title,
            description=course.description,
            number_of_credits=course.number_of_credits,
            difficulty=course.difficulty,
            status=course.status,
            owner_id=user["id"],
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    logger.info("Course created with id=%d", course_id)
    provisioning_status: str = "ready"
    provisioning_error: str | None = None
    try:
        await _create_lp_course(
            course_id=course_id,
            title=course.title,
            description=course.description,
            number_of_credits=course.number_of_credits,
            difficulty=course.difficulty,
            status=course.status,
            owner_id=user["id"],
        )
    except Exception as exc:
        provisioning_status = "failed"
        provisioning_error = "LP provisioning failed"
        try:
            await update_course_provisioning(course_id, provisioning_status, provisioning_error)
        except Exception as state_error:
            logger.error(
                "Unable to persist provisioning failure for course %d: %s",
                course_id,
                state_error,
            )
        logger.warning(
            "LP course sync failed for course %d (title=%r): %s",
            course_id,
            course.title,
            exc,
        )
    else:
        try:
            await update_course_provisioning(course_id, provisioning_status)
        except Exception as state_error:
            logger.error(
                "Unable to persist provisioning success for course %d: %s",
                course_id,
                state_error,
            )
    return Course(
        id=course_id,
        **course.model_dump(),
        owner_id=user["id"],
        provisioning_status=provisioning_status,
        provisioning_error=provisioning_error,
    )


async def _create_book_shelf(course_id: int, title: str) -> None:
    """Legacy helper — now handled inside _create_lp_course.

    Kept for backward compatibility; new code should use _create_lp_course
    which creates both lp_courses and lp_book_shelf in one transaction.
    """
    try:
        from learning_platform.api.deps import get_session_factory
        from learning_platform.infrastructure.persistence.models.book import (
            BookShelfRow,
        )

        session_factory = get_session_factory()
        async with session_factory() as session:
            session.add(BookShelfRow(name=title, course_id=course_id_to_uuid(course_id)))
            await session.commit()
    except Exception as exc:
        logger.warning(
            "LP book-shelf creation failed for course %d (title=%r): %s",
            course_id,
            title,
            exc,
        )


async def _create_lp_course(
    course_id: int,
    title: str,
    description: str,
    number_of_credits: int,
    difficulty: str,
    status: str,
    owner_id: int,
) -> None:
    """Persist LP course and book shelf rows directly (best-effort).

    Creates ``lp_courses`` and then ``lp_book_shelf`` in the same
    transaction, reusing the id from ``lp_courses`` for the shelf's
    ``course_id`` so both rows share the deterministic UUID derived
    from the integer ``course_id``.
    """
    try:
        from learning_platform.api.deps import get_session_factory
        from learning_platform.infrastructure.persistence.models.book import BookShelfRow
        from learning_platform.infrastructure.persistence.models.course import CourseRow

        lp_course_id = course_id_to_uuid(course_id)
        session_factory = get_session_factory()
        async with session_factory() as session:
            course_row = CourseRow(
                id=lp_course_id,
                title=title,
                description=description,
                number_of_credits=number_of_credits,
                difficulty=difficulty,
                status=status,
                owner_id=owner_id,
            )
            session.add(course_row)
            # Flush course first to satisfy FK (book_shelf.course_id -> lp_courses.id).
            # Flush is required for Postgres to order parent before child; fake test
            # sessions without flush are tolerated.
            if hasattr(session, "flush") and callable(getattr(session, "flush", None)):
                try:
                    await session.flush()
                except Exception as flush_exc:
                    msg = str(flush_exc).lower()
                    if "duplicate" in msg or "unique" in msg or "already exists" in msg:
                        if hasattr(session, "rollback") and callable(
                            getattr(session, "rollback", None)
                        ):
                            try:
                                await session.rollback()
                            except Exception:
                                pass
                        from sqlalchemy import select

                        existing = (
                            (
                                await session.execute(
                                    select(CourseRow).where(CourseRow.id == lp_course_id)
                                )
                            )
                            .scalars()
                            .first()
                        )
                        if existing is None:
                            raise
                        course_row = existing
                    else:
                        # FK ordering or other error — re-raise to outer handler
                        raise
            # Use the id from lp_courses for the shelf's course_id
            session.add(BookShelfRow(name=title, course_id=course_row.id))
            await session.commit()
    except Exception as exc:
        logger.warning(
            "LP course creation failed for course %d (title=%r): %s",
            course_id,
            title,
            exc,
        )


@router.delete("/courses/{course_id}", status_code=204)
async def delete_course_endpoint(
    course_id: int, user: dict[str, Any] = Depends(get_current_user)
) -> None:
    await require_course_manager(course_id, user)
    deleted: bool = await delete_course(course_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Course not found")
    logger.info("Course %d deleted by user %s", course_id, user["id"])


@router.post("/courses/{course_id}/provision", response_model=Course)
async def retry_course_provisioning(
    course_id: int, user: dict[str, Any] = Depends(get_current_user)
) -> Course:
    """Retry a failed LP mirror provisioning operation explicitly."""
    course = await require_course_manager(course_id, user)
    await update_course_provisioning(course_id, "pending")
    try:
        await _create_lp_course(
            course_id=course_id,
            title=course["title"],
            description=course["description"],
            number_of_credits=course["number_of_credits"],
            difficulty=course["difficulty"],
            status=course["status"],
            owner_id=course["owner_id"],
        )
        await update_course_provisioning(course_id, "ready")
    except Exception as error:
        await update_course_provisioning(course_id, "failed", "LP provisioning retry failed")
        raise HTTPException(status_code=502, detail="LP provisioning retry failed") from error
    updated = await get_course(course_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Course not found")
    return Course(**updated)


@router.get("/courses/{course_id}/study-plan", response_model=CourseStudyPlanResponse)
async def get_course_study_plan(
    course_id: int,
    user: dict[str, Any] = Depends(get_current_user),
) -> CourseStudyPlanResponse:
    """Return the book-structured study plan for a course.

    Reads the CanonicalBook produced by Pipeline 2 (BookPipeline) from the
    learning_platform database.  The response is structured as:
        Course → Chapter → Lesson → Page → ContentItem

    Each Lesson in the response includes:
      - lesson_id: master-it LessonModel.id (int) — use with progress/notes/flashcard APIs
      - unit_id: master-it UnitModel.id (int) — use with unit-scoped notes/flashcard APIs
    """
    course = await get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    await require_course_access(course_id, user, course)

    documents = await get_documents_by_course(course_id)

    # New shape: keep per-document plans and maintain a deprecated
    # flattened chapters list for backward compatibility.
    documents_payload: list[CourseStudyPlanDocument] = []
    all_chapters: list[Chapter] = []
    chapter_order_offset: int = 0

    skipped_documents: list[str] = []

    for doc in documents:
        document_id = str(doc.get("id") or "")
        document_name = str(doc.get("filename") or "")
        storage_path = str(doc.get("storage_path") or "").strip()
        if not storage_path:
            skipped_documents.append(document_id)
            documents_payload.append(
                CourseStudyPlanDocument(
                    document_id=document_id,
                    document_name=document_name,
                    chapters=[],
                )
            )
            continue

        lp_doc_uuid = lp_doc_uuid_from_storage_path(storage_path)
        doc_chapters = await _fetch_book_chapters(str(lp_doc_uuid), course_id, 0)

        documents_payload.append(
            CourseStudyPlanDocument(
                document_id=document_id,
                document_name=document_name,
                chapters=doc_chapters,
            )
        )

        if not doc_chapters:
            skipped_documents.append(document_id)
            continue

        all_chapters.extend(
            [
                chapter.model_copy(update={"order": chapter.order + chapter_order_offset})
                for chapter in doc_chapters
            ]
        )
        chapter_order_offset += len(doc_chapters)

    if skipped_documents:
        logger.info(
            "Study plan for course %d skipped %d document(s) without book output: %s",
            course_id,
            len(skipped_documents),
            ", ".join(skipped_documents),
        )

    return CourseStudyPlanResponse(
        course_id=course_id,
        course_title=course["title"],
        documents=documents_payload,
        chapters=all_chapters,
    )


@router.get("/courses/{course_id}/bookshelf", response_model=BookshelfResponse)
async def get_course_bookshelf(
    course_id: int,
    user: dict[str, Any] = Depends(get_current_user),
) -> BookshelfResponse:
    """Return the bookshelf for a course with its books.

    Bookshelf is 1:1 with course (lp_book_shelf.course_id == lp_courses.id).
    Each book exposes {id, title, study_plan_id}. If the shelf does not
    exist but the course does, an empty shelf is auto-created.
    """
    course = await get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")

    lp_course_id = course_id_to_uuid(course_id)
    shelf, books = await _get_or_create_bookshelf_with_books(
        course_id=course_id,
        lp_course_id=lp_course_id,
        course_title=str(course.get("title") or ""),
    )

    # Batch fetch study_plan_id per book.document_id (single latest per document)
    study_plan_by_doc: dict[UUID, UUID] = {}
    if books:
        try:
            from learning_platform.config import Settings
            from learning_platform.infrastructure.persistence.engine import create_engine
            from learning_platform.infrastructure.persistence.models.sequence import StudyPlanRow
            from learning_platform.infrastructure.persistence.session import create_session_factory
            from sqlalchemy import select
            from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

            settings = Settings()
            engine = create_engine(settings)
            factory: async_sessionmaker[AsyncSession] = create_session_factory(engine)
            try:
                doc_ids = [b.document_id for b in books]
                async with factory() as session:
                    # Latest study plan per document (ORDER BY created_at DESC)
                    # Use DISTINCT ON equivalent via Python dedup since we order globally
                    stmt = (
                        select(StudyPlanRow.document_id, StudyPlanRow.id)
                        .where(StudyPlanRow.document_id.in_(doc_ids))
                        .order_by(StudyPlanRow.document_id, StudyPlanRow.created_at.desc())
                    )
                    rows = (await session.execute(stmt)).all()
                    for doc_id, plan_id in rows:
                        if doc_id not in study_plan_by_doc:
                            study_plan_by_doc[doc_id] = plan_id
            finally:
                await engine.dispose()
        except Exception as exc:
            logger.warning("Failed to fetch study_plan_ids for bookshelf %s: %s", shelf.id, exc)

    book_infos: list[BookInfo] = []
    for book in books:
        book_infos.append(
            BookInfo(
                id=book.id,
                title=book.title or "",
                study_plan_id=study_plan_by_doc.get(book.document_id),
            )
        )

    return BookshelfResponse(
        id=shelf.id,
        course_id=course_id,
        name=shelf.name,
        books=book_infos,
    )


async def _get_or_create_bookshelf_with_books(
    course_id: int,
    lp_course_id: UUID,
    course_title: str,
) -> tuple[Any, list[Any]]:
    """Fetch or auto-create BookShelfRow and its books.

    Returns (shelf_row, list[BookRow]).
    """
    from learning_platform.config import Settings
    from learning_platform.infrastructure.persistence.engine import create_engine
    from learning_platform.infrastructure.persistence.models.book import (
        BookRow,
        BookShelfDocumentRow,
        BookShelfRow,
    )
    from learning_platform.infrastructure.persistence.session import create_session_factory
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from sqlalchemy.exc import IntegrityError

    settings = Settings()
    engine = create_engine(settings)
    factory: async_sessionmaker[AsyncSession] = create_session_factory(engine)
    try:
        async with factory() as session:
            shelf = (
                (
                    await session.execute(
                        select(BookShelfRow).where(BookShelfRow.course_id == lp_course_id)
                    )
                )
                .scalars()
                .first()
            )
            if shelf is None:
                # Per spec: if lp_course does not exist -> 404, else auto-create empty shelf
                from learning_platform.infrastructure.persistence.models.course import (
                    CourseRow as LPCourseRow,
                )

                lp_course = (
                    (
                        await session.execute(
                            select(LPCourseRow).where(LPCourseRow.id == lp_course_id)
                        )
                    )
                    .scalars()
                    .first()
                )
                if lp_course is None:
                    raise HTTPException(status_code=404, detail="LP course not found")
                shelf = BookShelfRow(name=course_title, course_id=lp_course_id)
                session.add(shelf)
                try:
                    await session.commit()
                    await session.refresh(shelf)
                except IntegrityError:
                    await session.rollback()
                    shelf = (
                        (
                            await session.execute(
                                select(BookShelfRow).where(BookShelfRow.course_id == lp_course_id)
                            )
                        )
                        .scalars()
                        .first()
                    )
                    if shelf is None:
                        raise HTTPException(status_code=500, detail="Failed to create bookshelf")
                # No books yet for newly created shelf
                return shelf, []

            # Existing shelf — fetch books by book_shelf_id, fallback via link table
            books = (
                (
                    await session.execute(
                        select(BookRow)
                        .where(BookRow.book_shelf_id == shelf.id)
                        .order_by(BookRow.created_at)
                    )
                )
                .scalars()
                .all()
            )
            if not books:
                # Legacy path: books linked only via lp_book_shelf_documents
                books = (
                    (
                        await session.execute(
                            select(BookRow)
                            .join(
                                BookShelfDocumentRow,
                                BookShelfDocumentRow.document_id == BookRow.document_id,
                            )
                            .where(BookShelfDocumentRow.book_shelf_id == shelf.id)
                            .order_by(BookRow.created_at)
                        )
                    )
                    .scalars()
                    .all()
                )
            return shelf, list(books)
    finally:
        await engine.dispose()


async def _fetch_book_chapters(
    doc_id_str: str,
    course_id: int,
    order_offset: int = 0,
) -> list[Chapter]:
    """Fetch book chapters from the LP database for a given document ID.

    Also back-populates master-it integer PKs (lesson_id, unit_id) on each
    Lesson by joining BookLesson.unit_id → LessonModel.plan_lesson_id.

    Returns an empty list if no book has been assembled for the document yet.
    """
    from learning_platform.config import Settings
    from learning_platform.infrastructure.persistence.engine import create_engine
    from learning_platform.infrastructure.persistence.repositories.book import (
        BookRepository,
    )
    from learning_platform.infrastructure.persistence.session import (
        create_session_factory,
    )
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    settings = Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+asyncpg://postgres_user:secure_password_here@localhost:5433/learning_platform_testing",
        )
    )
    engine = create_engine(settings)
    factory: async_sessionmaker[AsyncSession] = create_session_factory(engine)

    try:
        doc_uuid = UUID(doc_id_str)

        async with factory() as session:
            repo = BookRepository(session)
            book = await repo.find_by_document(doc_uuid)

        if book is None:
            return []

        plan_lesson_ids: list[str] = []
        for bc in book.chapters:
            for bl in bc.lessons:
                if bl.unit_id is not None:
                    plan_lesson_ids.append(str(bl.unit_id))

        lesson_rows_by_plan_id = await get_lessons_by_plan_ids_for_course(
            course_id, plan_lesson_ids
        )
        plan_to_lesson: dict[str, dict[str, Any]] = {
            str(row["plan_lesson_id"]): row
            for row in lesson_rows_by_plan_id
            if row.get("plan_lesson_id")
        }

        section_ids_seen: list[int] = list(
            {
                int(row["section_id"])
                for row in lesson_rows_by_plan_id
                if isinstance(row.get("section_id"), int)
            }
        )

        section_rows = await get_sections_by_ids(section_ids_seen)
        section_to_unit: dict[int, int] = {s["id"]: s["unit_id"] for s in section_rows}
        assigned_lesson_ids: set[int] = set()

        chapters: list[Chapter] = []
        for bc in book.chapters:
            lessons: list[Lesson] = []
            chapter_unit_id: int | None = None

            for bl in bc.lessons:
                pages: list[Page] = []
                for bp in bl.pages:
                    pages.append(
                        Page(
                            id=str(bp.id),
                            page_number=bp.page_number,
                            order=bp.order,
                            items=[_serialize_item(item) for item in bp.items],
                            metadata=bp.metadata or {},
                        )
                    )

                lesson_id: int | None = None
                lesson_unit_id: int | None = None
                if bl.unit_id is not None:
                    lesson_row = plan_to_lesson.get(str(bl.unit_id))
                else:
                    lesson_row = None

                if lesson_row is None:
                    logger.warning(
                        "No LearningUnit UUID mapping for book lesson %s in course %d; "
                        "content is returned without backend progress identity",
                        bl.id,
                        course_id,
                    )

                if lesson_row and isinstance(lesson_row.get("id"), int):
                    raw_lesson_id = lesson_row.get("id")
                    raw_section_id = lesson_row.get("section_id")
                    if isinstance(raw_lesson_id, int):
                        lesson_id = raw_lesson_id
                        assigned_lesson_ids.add(lesson_id)
                    if isinstance(raw_section_id, int):
                        lesson_unit_id = section_to_unit.get(raw_section_id)
                    if chapter_unit_id is None:
                        chapter_unit_id = lesson_unit_id

                lessons.append(
                    Lesson(
                        id=str(bl.id),
                        title=bl.title,
                        order=bl.order,
                        pages=pages,
                        lesson_id=lesson_id,
                        unit_id=lesson_unit_id,
                    )
                )

            chapters.append(
                Chapter(
                    id=str(bc.id),
                    title=bc.title,
                    order=bc.order + order_offset,
                    lessons=lessons,
                    unit_id=chapter_unit_id,
                )
            )
        return chapters
    except ValidationError as exc:
        logger.exception("Invalid book payload for document %s", doc_id_str)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to serialize study plan for document {doc_id_str}",
        ) from exc
    except ValueError as exc:
        logger.exception("Invalid document UUID for study plan lookup: %s", doc_id_str)
        raise HTTPException(
            status_code=500,
            detail=f"Invalid LP document ID for study plan lookup: {doc_id_str}",
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed loading study plan book for document %s", doc_id_str)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load study plan for document {doc_id_str}",
        ) from exc
    finally:
        await engine.dispose()


def _serialize_item(item: object) -> dict:
    """Convert a ContentItem domain object to a dict for the API response."""
    model_dump = getattr(item, "model_dump", None)
    if callable(model_dump):
        raw_payload = model_dump(mode="json")
        if not isinstance(raw_payload, Mapping):
            return {}
        payload = dict(raw_payload)
        item_id = payload.get("id")
        if item_id is not None:
            payload["id"] = str(item_id)
        return payload
    if isinstance(item, dict):
        payload = dict(item)
        item_id = payload.get("id")
        if item_id is not None:
            payload["id"] = str(item_id)
        return payload
    return {}
