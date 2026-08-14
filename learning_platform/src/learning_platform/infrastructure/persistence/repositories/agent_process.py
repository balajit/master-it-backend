from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update

from learning_platform.infrastructure.persistence.models.agent_process import AgentProcessRow
from learning_platform.infrastructure.persistence.repositories.base import BaseRepository

_LOG = logging.getLogger(__name__)

MAX_RETRIES: int = 3


class AgentProcessRepository(BaseRepository[AgentProcessRow]):
    model_class = AgentProcessRow

    async def find_by_document_id(self, document_id: UUID) -> AgentProcessRow | None:
        stmt = select(AgentProcessRow).where(AgentProcessRow.document_id == document_id)
        return (await self._session.execute(stmt)).scalars().first()

    async def find_pending(self, limit: int = 10) -> list[AgentProcessRow]:
        stmt = (
            select(AgentProcessRow)
            .where(AgentProcessRow.status == "pending")
            .order_by(AgentProcessRow.created_at.asc(), AgentProcessRow.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_entry(
        self, document_id: UUID, document_process_id: UUID | None = None
    ) -> AgentProcessRow:
        row = AgentProcessRow(
            document_id=document_id,
            document_process_id=document_process_id,
            status="pending",
            retry_count=0,
            max_retries=MAX_RETRIES,
        )
        row = await self._session.merge(row)
        await self._session.flush()
        _LOG.info(
            "Created agent_process entry: document_id=%s document_process_id=%s id=%s",
            document_id,
            document_process_id,
            row.id,
        )
        return row

    async def reset_entry(
        self, row: AgentProcessRow, document_process_id: UUID | None = None
    ) -> None:
        row = await self._session.merge(row)
        row.status = "pending"
        row.retry_count = 0
        row.error_message = None
        if document_process_id is not None:
            row.document_process_id = document_process_id
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()
        _LOG.info(
            "Reset agent_process entry: document_id=%s document_process_id=%s id=%s",
            row.document_id,
            row.document_process_id,
        )

    async def mark_processing(self, row: AgentProcessRow) -> None:
        row = await self._session.merge(row)
        row.status = "processing"
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def mark_completed(self, row: AgentProcessRow) -> None:
        row = await self._session.merge(row)
        row.status = "completed"
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def mark_failed(self, row: AgentProcessRow, error_message: str) -> None:
        row = await self._session.merge(row)
        row.status = "failed"
        row.error_message = error_message
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def mark_retry(self, row: AgentProcessRow, error_message: str) -> None:
        row = await self._session.merge(row)
        row.status = "pending"
        row.retry_count += 1
        row.error_message = error_message
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def find_processing(self, limit: int = 100) -> list[AgentProcessRow]:
        stmt = (
            select(AgentProcessRow)
            .where(AgentProcessRow.status == "processing")
            .order_by(AgentProcessRow.created_at.asc(), AgentProcessRow.id.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def requeue_processing_after_restart(
        self, row: AgentProcessRow, message: str
    ) -> None:
        row = await self._session.merge(row)
        if row.retry_count + 1 >= row.max_retries:
            row.status = "failed"
            row.error_message = message
        else:
            row.status = "pending"
            row.retry_count += 1
            row.error_message = message
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def mark_cancelled(self, row: AgentProcessRow, reason: str) -> None:
        """Mark a row as cancelled (superseded by a newer run for the same document)."""
        row = await self._session.merge(row)
        row.status = "cancelled"
        row.error_message = reason
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()

    async def find_latest_id_by_document_id(self, document_id: UUID) -> UUID | None:
        """Return the most recently enqueued run ID for a document."""
        stmt = (
            select(AgentProcessRow.id)
            .where(AgentProcessRow.document_id == document_id)
            .order_by(AgentProcessRow.created_at.desc(), AgentProcessRow.id.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def cancel_superseded(self, document_id: UUID, keep_id: UUID) -> int:
        """Cancel all pending rows for document_id except ``keep_id``.

        Returns the number of rows cancelled.
        """
        stmt = (
            update(AgentProcessRow)
            .where(
                AgentProcessRow.document_id == document_id,
                AgentProcessRow.id != keep_id,
                AgentProcessRow.status == "pending",
            )
            .values(
                status="cancelled",
                error_message="Superseded by a newer run for the same document",
                updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        count: int = result.rowcount  # type: ignore[assignment]
        if count:
            _LOG.info(
                "Cancelled %d superseded agent_process row(s) for document %s",
                count,
                document_id,
            )
        return count
