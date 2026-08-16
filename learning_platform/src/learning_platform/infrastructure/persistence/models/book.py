"""ORM models for the canonical book structure.

Tables (all singular names):
    lp_books                 - one row per CanonicalBook (book metadata)
    lp_book_shelf            - one row per course_id
    lp_book_shelf_documents  - many-to-many link between shelf and documents
    lp_book_chapter          — one row per chapter in a document
    lp_book_lesson           — one row per lesson, FK to chapter
    lp_book_page             — one row per page slice, FK to lesson
    lp_book_item             — one row per content block, FK to page
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from learning_platform.infrastructure.persistence.models.base import Base, JsonType


class BookRow(Base):
    """Top-level book record for a CanonicalBook."""

    __tablename__ = "lp_books"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_documents.id", ondelete="CASCADE"), unique=True, index=True
    )
    book_shelf_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now(), nullable=True
    )


class BookChapterRow(Base):
    __tablename__ = "lp_book_chapter"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_documents.id", ondelete="CASCADE"), index=True
    )
    book_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lp_books.id", ondelete="CASCADE"), nullable=True, index=True
    )
    unit_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    order: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )


class BookLessonRow(Base):
    __tablename__ = "lp_book_lesson"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_book_chapter.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    order: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )


class BookPageRow(Base):
    __tablename__ = "lp_book_page"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lesson_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_book_lesson.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, default=0)
    order: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )


class BookItemRow(Base):
    __tablename__ = "lp_book_item"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_book_page.id", ondelete="CASCADE"), index=True
    )
    item_type: Mapped[str] = mapped_column(String(32), default="text", name="type")
    order: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[int] = mapped_column(Integer, default=0)
    content_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="content", nullable=True
    )
    bbox_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="bbox", nullable=True
    )
    style_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="style", nullable=True
    )
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )


# ── Learning platform (lp_) domain ────────────────────────────────────────────


class BookShelfRow(Base):
    """A named shelf grouping of course content (lp_ domain).

    ``course_id`` is a FK to ``lp_courses.id`` so every shelf is anchored to
    an LP course. LP tables may reference each other; cross-domain references
    to non-lp tables remain plain UUIDs.
    """

    __tablename__ = "lp_book_shelf"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String, nullable=False)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now(), nullable=True
    )


class BookShelfDocumentRow(Base):
    """Many-to-many link between a book shelf and its documents (lp_ domain)."""

    __tablename__ = "lp_book_shelf_documents"

    book_shelf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_book_shelf.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lp_documents.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
