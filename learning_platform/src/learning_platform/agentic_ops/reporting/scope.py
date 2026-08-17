"""Graph-based scope resolution: ``ReportScope`` -> traversal seed points.

The graph traversal is seeded from scope anchors: a document scope starts at
``lp_documents`` with the resolved LP document id, a course scope starts at
``lp_courses``, and a global scope seeds every root table with its distinct
primary-key values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import networkx as nx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.agentic_ops.contracts.mcp import ReportScope
from learning_platform.service import stable_doc_id


@dataclass(frozen=True, slots=True)
class ScopeSeed:
    """A single graph-traversal start point for a report scope."""

    start_table: str
    start_column: str
    start_ids: list[Any]


_SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _lp_doc_uuid_from_storage_path(storage_path: str) -> str:
    return str(UUID(stable_doc_id(storage_path)[:32]))


def _is_uuid_like(value: str) -> bool:
    try:
        UUID(value)
        return True
    except ValueError:
        return False


class GraphScopeResolver:
    """Resolve a ``ReportScope`` into traversal seeds over the metadata graph."""

    async def resolve(
        self,
        *,
        session: AsyncSession,
        scope: ReportScope,
        graph: nx.DiGraph,
    ) -> list[ScopeSeed]:
        if scope.kind == "course":
            if scope.course_id is None:
                raise ValueError("course_id is required for course scope")
            return [
                ScopeSeed(
                    start_table="lp_courses",
                    start_column="id",
                    start_ids=[scope.course_id],
                )
            ]
        if scope.kind == "document":
            if not scope.document_id:
                raise ValueError("document_id is required for document scope")
            lp_uuid = await self._resolve_lp_document_uuid(session, scope.document_id)
            start_ids: list[Any] = [lp_uuid] if lp_uuid else []
            return [ScopeSeed(start_table="lp_documents", start_column="id", start_ids=start_ids)]
        if scope.kind == "document_process":
            if scope.document_process_id is None:
                raise ValueError("document_process_id is required for document_process scope")
            return [
                ScopeSeed(
                    start_table="lp_document_process",
                    start_column="id",
                    start_ids=[str(scope.document_process_id)],
                )
            ]
        return await self._global_seeds(session=session, graph=graph)

    async def _global_seeds(
        self,
        *,
        session: AsyncSession,
        graph: nx.DiGraph,
    ) -> list[ScopeSeed]:
        seeds: list[ScopeSeed] = []
        for node in sorted(graph.nodes):
            # Ignore self-referential FKs (e.g., lp_document_process.original_process_id)
            if any(pred != node for pred in graph.predecessors(node)):
                continue
            pk_columns = sorted(
                {
                    edge_data["parent_pk"]
                    for _, _, edge_data in graph.out_edges(node, data=True)
                }
            )
            seed_column = pk_columns[0] if pk_columns else "id"
            start_ids = await self._distinct_values(session, node, seed_column)
            seeds.append(
                ScopeSeed(
                    start_table=node,
                    start_column=seed_column,
                    start_ids=start_ids,
                )
            )
        return seeds

    async def _distinct_values(
        self,
        session: AsyncSession,
        table: str,
        column: str,
    ) -> list[Any]:
        if not _SAFE_IDENTIFIER.match(table) or not _SAFE_IDENTIFIER.match(column):
            raise ValueError(f"Invalid identifier: table={table!r} col={column!r}")
        result = await session.execute(
            text(f'SELECT DISTINCT "{column}" FROM "{table}"')
        )
        return [row[0] for row in result.fetchall()]

    async def _resolve_lp_document_uuid(
        self,
        session: AsyncSession,
        document_id: str,
    ) -> str | None:
        storage_path = await self._legacy_storage_path(session, document_id)
        if storage_path:
            # Primary: match lp_documents.source against the process abs_path
            # (and the stored path directly) — no CWD dependence.
            for sql in (
                (
                    "SELECT lp.id "
                    "FROM lp_documents lp "
                    "JOIN lp_document_process p ON p.abs_path = lp.source "
                    "WHERE p.abs_path = :storage_path "
                    "LIMIT 1"
                ),
                ("SELECT lp.id FROM lp_documents lp WHERE lp.source = :storage_path LIMIT 1"),
            ):
                value = await self._try_scalar(session, sql, {"storage_path": storage_path})
                if value is not None:
                    return str(value)
            # Fallback: legacy deterministic hash of the stored path.
            return _lp_doc_uuid_from_storage_path(storage_path)
        if _is_uuid_like(document_id):
            return document_id
        return None

    async def _legacy_storage_path(
        self,
        session: AsyncSession,
        document_id: str,
    ) -> str | None:
        value = await self._try_scalar(
            session,
            "SELECT d.storage_path FROM documents d WHERE d.id = :document_id",
            {"document_id": document_id},
        )
        return str(value) if value else None

    async def _try_scalar(
        self,
        session: AsyncSession,
        sql: str,
        params: dict[str, Any],
    ) -> Any:
        try:
            return await session.scalar(text(sql), params)
        except Exception:
            return None
