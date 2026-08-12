"""Seeding helpers shared by the reporting test modules."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.infrastructure.persistence.models import (
    AgentFlashcardRow,
    AgentLessonCompletionRow,
    AgentLessonProgressRow,
    AgentProcessRow,
    BookChapterRow,
    BookItemRow,
    BookLessonRow,
    BookPageRow,
    BookProcessRow,
    CanonicalDocumentRow,
    DocumentImageRow,
    DocumentProcessRow,
)

LEGACY_STORAGE_PATH = "uploads/test.pdf"


def _now() -> datetime:
    return datetime.now(UTC)


async def seed_legacy_course(
    session: AsyncSession,
    *,
    document_id: int = 1,
    storage_path: str = LEGACY_STORAGE_PATH,
) -> None:
    """Insert one legacy document wired to course 10 (units/sections/lessons)."""
    await session.execute(
        text("INSERT INTO documents (id, storage_path, filename) VALUES (:id, :sp, :fn)"),
        {"id": document_id, "sp": storage_path, "fn": "test.pdf"},
    )
    await session.execute(text("INSERT INTO courses (id) VALUES (10)"))
    await session.execute(
        text("INSERT INTO course_documents (document_id, course_id) VALUES (:doc_id, 10)"),
        {"doc_id": document_id},
    )
    await session.execute(text("INSERT INTO units (id, course_id) VALUES (20, 10)"))
    await session.execute(text("INSERT INTO sections (id, unit_id) VALUES (30, 20)"))
    await session.execute(
        text(
            "INSERT INTO lessons (id, section_id, title, plan_lesson_id) "
            "VALUES (40, 30, 'Legacy lesson', 'plan-1')"
        )
    )
    await session.execute(text("INSERT INTO course_enrollments (id, course_id) VALUES (50, 10)"))
    await session.commit()


async def seed_legacy_document(
    session: AsyncSession,
    *,
    document_id: int = 1,
    storage_path: str = LEGACY_STORAGE_PATH,
) -> None:
    """Insert a legacy document + course mapping but no course content.

    Represents the "uploaded but never structured" hole the triage agent must
    surface (no units/sections/lessons for the course).
    """
    await session.execute(
        text("INSERT INTO documents (id, storage_path, filename) VALUES (:id, :sp, :fn)"),
        {"id": document_id, "sp": storage_path, "fn": "test.pdf"},
    )
    await session.execute(text("INSERT INTO courses (id) VALUES (10)"))
    await session.execute(
        text("INSERT INTO course_documents (document_id, course_id) VALUES (:doc_id, 10)"),
        {"doc_id": document_id},
    )
    await session.commit()


async def seed_lp_doc_chain(
    session: AsyncSession,
    *,
    storage_path: str = LEGACY_STORAGE_PATH,
    orphan_book_process: bool = True,
) -> dict[str, object]:
    """Insert a full lp pipeline -> document -> book -> agent-output chain.

    Returns the created ORM objects keyed by role.  When ``orphan_book_process``
    is True a ``lp_book_process`` row pointing at a non-existent document is
    added so weak-FK holes are present in the data.
    """
    process = DocumentProcessRow(source="", abs_path=storage_path, status="completed")
    session.add(process)
    document = CanonicalDocumentRow(source=storage_path, title="Test doc")
    session.add(document)
    await session.flush()

    chapter = BookChapterRow(document_id=document.id, title="Chapter 1")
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

    image = DocumentImageRow(
        document_id=document.id,
        node_id=uuid.uuid4(),
        image_format="PNG",
        image_data=b"\x89PNG\r\n\x1a\n",
    )
    session.add(image)

    flashcard = AgentFlashcardRow(
        document_id=str(document.id),
        lesson_id=str(lesson.id),
        front="What is triage?",
        back="Observation, not enforcement.",
    )
    session.add(flashcard)

    agent_process = AgentProcessRow(
        document_id=str(document.id),
        status="completed",
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(agent_process)
    await session.flush()

    progress = AgentLessonProgressRow(
        agent_process_id=agent_process.id,
        document_id=str(document.id),
        lesson_id=str(lesson.id),
        status="completed",
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(progress)
    completion = AgentLessonCompletionRow(
        agent_process_id=agent_process.id,
        document_id=str(document.id),
        lesson_id=str(lesson.id),
        agent_type="flashcards",
        ran_at=_now(),
    )
    session.add(completion)

    if orphan_book_process:
        session.add(
            BookProcessRow(
                document_id="00000000-0000-0000-0000-000000000000",
                status="failed",
                created_at=_now(),
                updated_at=_now(),
            )
        )

    await session.commit()
    return {
        "process": process,
        "document": document,
        "chapter": chapter,
        "lesson": lesson,
        "page": page,
        "item": item,
        "image": image,
        "flashcard": flashcard,
        "agent_process": agent_process,
        "progress": progress,
        "completion": completion,
    }


async def seed_partial_lp_doc(
    session: AsyncSession, *, storage_path: str = LEGACY_STORAGE_PATH
) -> dict[str, object]:
    """Insert only the process + document rows (no book/agent outputs).

    Represents the "holes in the data" a triage agent must discover: the
    document processed but nothing downstream was produced.
    """
    process = DocumentProcessRow(source="", abs_path=storage_path, status="completed")
    session.add(process)
    document = CanonicalDocumentRow(source=storage_path, title="Partial doc")
    session.add(document)
    await session.commit()
    return {"process": process, "document": document}
