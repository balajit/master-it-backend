"""Scope resolution: ``ReportScope`` -> bound SQL parameters.

Document scope resolves ``lp_documents.id`` primarily by matching
``lp_documents.source`` against the document's stored path, with the legacy
``documents.storage_path`` + ``stable_doc_id()`` hash as a fallback.  The
fallback is deliberately secondary because ``stable_doc_id`` resolves paths
against the process CWD.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.agentic_ops.contracts.mcp import ReportScope
from learning_platform.service import stable_doc_id


def _lp_doc_uuid_from_storage_path(storage_path: str) -> str:
    return str(UUID(stable_doc_id(storage_path)[:32]))


def _is_uuid_like(value: str) -> bool:
    try:
        UUID(value)
        return True
    except ValueError:
        return False


class ScopeResolver:
    """Resolve a ``ReportScope`` into the bind parameters SQL templates need."""

    async def resolve(
        self,
        *,
        session: AsyncSession,
        scope: ReportScope,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "scope_kind": scope.kind,
            "document_id": scope.document_id,
            "course_id": scope.course_id,
        }

        if scope.kind == "global":
            return params
        if scope.kind == "course":
            if scope.course_id is None:
                raise ValueError("course_id is required for course scope")
            params["course_id"] = scope.course_id
            return params
        if not scope.document_id:
            raise ValueError("document_id is required for document scope")

        params["course_id"] = await self._resolve_course_id(session, scope.document_id)
        params["lp_document_uuid"] = await self._resolve_lp_document_uuid(
            session, scope.document_id
        )
        return params

    async def _resolve_course_id(
        self,
        session: AsyncSession,
        document_id: str,
    ) -> int | None:
        try:
            value = await session.scalar(
                text(
                    "SELECT cd.course_id "
                    "FROM course_documents cd "
                    "WHERE cd.document_id = :document_id "
                    "LIMIT 1"
                ),
                {"document_id": document_id},
            )
        except Exception:
            return None
        return int(value) if value is not None else None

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
