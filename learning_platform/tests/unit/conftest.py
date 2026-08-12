"""Shared fixtures for reporting tests (registry, generator, service).

Kept at ``tests/unit`` level so the three reporting test files share the same
in-memory engine + generated-SQL setup.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

LEGACY_DDL = """
CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    storage_path TEXT,
    filename TEXT
);
CREATE TABLE courses (
    id INTEGER PRIMARY KEY
);
CREATE TABLE course_documents (
    document_id TEXT,
    course_id INTEGER,
    PRIMARY KEY (course_id, document_id)
);
CREATE TABLE units (
    id INTEGER PRIMARY KEY,
    course_id INTEGER
);
CREATE TABLE sections (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER
);
CREATE TABLE lessons (
    id INTEGER PRIMARY KEY,
    section_id INTEGER,
    title TEXT,
    plan_lesson_id TEXT
);
CREATE TABLE course_enrollments (
    id INTEGER PRIMARY KEY,
    course_id INTEGER
);
"""


@pytest.fixture
async def report_engine():
    from sqlalchemy import text

    from learning_platform.infrastructure.persistence.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for statement in LEGACY_DDL.split(";"):
            if statement.strip():
                await conn.execute(text(statement))
    yield engine
    await engine.dispose()


@pytest.fixture
async def report_session_factory(report_engine):
    return async_sessionmaker(report_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def report_session(report_session_factory):
    async with report_session_factory() as session:
        yield session


@pytest.fixture
def report_sql_root(tmp_path):
    return tmp_path / "sql"


@pytest.fixture
async def report_service(report_session_factory, report_sql_root):
    from learning_platform.agentic_ops.reporting.service import TriageReportService

    service = TriageReportService(
        session_factory=report_session_factory,
        sql_root=report_sql_root,
    )
    return service
