"""Shared fixtures for graph-based reporting tests.

Kept at ``tests/unit`` level so the graph reporting tests share the same
in-memory SQLite engine + session factory + SQLMetadataManager subclass.
The schema graph is derived from the SQLAlchemy ``lp_*`` model FKs instead of
Postgres ``information_schema``.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from learning_platform.agentic_ops.mcp_server.sql_metadata_gen import (
    MetadataEdge,
    SQLMetadataManager,
)


class SqliteSQLMetadataManager(SQLMetadataManager):
    """Build the schema graph from the SQLAlchemy lp_* model FKs on SQLite.

    The production manager reflects Postgres ``information_schema`` (which does
    not exist on SQLite); tests substitute the declarative model metadata.
    """

    def __init__(self, engine: Any) -> None:
        super().__init__(cache_path="")
        self._engine = engine

    async def get_active_edges(self, session: AsyncSession) -> list[MetadataEdge]:
        _ = session
        from learning_platform.infrastructure.persistence.models.base import Base

        edges: list[MetadataEdge] = []
        for table in Base.metadata.sorted_tables:
            if not table.name.startswith("lp_"):
                continue
            for fk in table.foreign_keys:
                parent_table = fk.column.table
                if not parent_table.name.startswith("lp_"):
                    continue
                edges.append(
                    MetadataEdge(
                        parent=parent_table.name,
                        child=table.name,
                        child_fk=fk.parent.name,
                        parent_pk=fk.column.name,
                    )
                )
        return edges


@pytest.fixture
async def graph_engine():
    from learning_platform.infrastructure.persistence.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def graph_session_factory(graph_engine):
    return async_sessionmaker(graph_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def graph_session(graph_session_factory):
    async with graph_session_factory() as session:
        yield session


@pytest.fixture
async def graph_service(graph_engine, graph_session_factory):
    from learning_platform.agentic_ops.reporting.full_triage_reporting_service import (
        FullTreeTriageReportingService,
    )
    from learning_platform.agentic_ops.reporting.graph_reporting_service import (
        GraphReportService,
    )

    full_service = FullTreeTriageReportingService()
    full_service.metadata_manager = SqliteSQLMetadataManager(graph_engine)
    async with graph_session_factory() as session:
        await full_service.boot_up(session)
    return GraphReportService(
        session_factory=graph_session_factory,
        full_service=full_service,
    )
