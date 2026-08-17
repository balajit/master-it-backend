from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import async_sessionmaker

if TYPE_CHECKING:
    from learning_platform.service import LearningPlatformService

from learning_platform.security import InvalidPathError, resolve_safe_path

_LOG = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS: int = 10
BOOK_POLL_INTERVAL_SECONDS: int = 30
AGENT_POLL_INTERVAL_SECONDS: int = 60
MAX_RETRIES: int = 3


class FilePoller:
    """Monitors ``registry.txt`` and creates ``lp_document_process`` entries.

    State machine (DB-driven)::

        registry.txt  ──→  lp_document_process (status=pending)
                                  │
                          ┌──────┴──────┐
                          ▼             ▼
                    processing       processing
                          │             │
                    ┌─────┴─────┐  failure (< max)
                    ▼           ▼       └──→ pending (retry+1)
               completed    failed (>= max)
    """

    def __init__(
        self,
        upload_path: str,
        session_factory: async_sessionmaker,
        service: object | None = None,
        poll_interval: int = POLL_INTERVAL_SECONDS,
    ) -> None:
        self._upload_path = upload_path
        self._registry_path = Path(upload_path) / "registry.txt"
        self._session_factory = session_factory
        self._poll_interval = poll_interval
        if service is not None:
            self._service: LearningPlatformService = service  # type: ignore[assignment]
        else:
            from learning_platform.service import get_service

            self._service = get_service()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._process_lock = asyncio.Lock()
        self._processing_recovery_done = False

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def start(self) -> None:
        _LOG.info(
            "FilePoller started (interval=%ds, registry=%s)",
            self._poll_interval,
            self._registry_path,
        )
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        _LOG.info("FilePoller stopping...")
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        """Main polling loop."""
        while not self._stop_event.is_set():
            try:
                await self._sync_registry_to_db()
                await self._process_pending()
            except Exception:
                _LOG.exception("Poller iteration failed")
            await asyncio.sleep(self._poll_interval)

    # ── registry.txt → lp_document_process ───────────────────────────────────

    async def _sync_registry_to_db(self) -> None:
        """Atomically swap the registry file and create ``lp_document_process`` rows
        for any paths not yet tracked in the database."""
        swap_path = self._registry_path.with_suffix(".txt.processing")

        # Atomically rename the file so concurrent writes by register_document()
        # either complete before the rename or create a fresh registry.txt.
        try:
            os.rename(self._registry_path, swap_path)
        except FileNotFoundError:
            return

        try:
            lines = await run_in_threadpool(self._read_file_lines, swap_path)

            from learning_platform.infrastructure.persistence.repositories import (
                DocumentProcessRepository,
            )

            async with self._session_factory() as session:
                repo = DocumentProcessRepository(session)
                for line in lines:
                    rel_path: str = line.strip()
                    if not rel_path:
                        continue
                    try:
                        safe_abs = resolve_safe_path(Path(self._upload_path), rel_path)
                    except InvalidPathError:
                        _LOG.warning("Skipping unsafe registry path: %s", rel_path)
                        continue
                    existing = await repo.find_by_source(rel_path)
                    if existing is not None:
                        continue
                    abs_path: str = str(safe_abs)
                    await repo.create_entry(rel_path, abs_path)
                await session.commit()
        finally:
            # Remove the swapped file regardless of outcome
            if swap_path.exists():
                os.remove(swap_path)

    @staticmethod
    def _read_file_lines(path: Path) -> list[str]:
        """Read all lines from a file using blocking I/O in threadpool context."""
        with open(path, encoding="utf-8") as f:
            return f.readlines()

    # ── Process pending entries from DB ──────────────────────────────────────

    async def _process_pending(self) -> None:
        """Pick up pending entries from ``lp_document_process`` and process
        them, updating state along the way."""
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )

        async with self._process_lock:
            if not self._processing_recovery_done:
                await self._recover_processing_rows_after_restart()

            async with self._session_factory() as session:
                repo = DocumentProcessRepository(session)
                pending = await repo.find_pending()

            for row in pending:
                await self._try_process(row)

    async def _recover_processing_rows_after_restart(self) -> None:
        """Requeue in-flight processing rows once at poller startup.

        This recovery is intentionally one-time. Running it repeatedly causes
        active in-progress jobs to be reset to pending and reprocessed.
        """
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )

        recovered_count = 0
        reconciled_count = 0
        async with self._session_factory() as session:
            repo = DocumentProcessRepository(session)
            processing = await repo.find_processing()
            for row in processing:
                if getattr(row, "last_completed_stage", None) == "pipeline":
                    reconciled = await self._reconcile_pipeline_waiting_row(session, row)
                    if reconciled:
                        reconciled_count += 1
                    continue
                await repo.requeue_processing_after_restart(
                    row,
                    "Recovered processing row after restart",
                )
                recovered_count += 1

            if recovered_count > 0 or reconciled_count > 0:
                await session.commit()

        self._processing_recovery_done = True
        if recovered_count > 0:
            _LOG.info("Recovered %d in-flight processing rows", recovered_count)
        if reconciled_count > 0:
            _LOG.info("Reconciled %d pipeline-waiting rows", reconciled_count)

    async def _reconcile_pipeline_waiting_row(self, session, row) -> bool:
        """Reconcile a ``processing`` row that is waiting on BookPipeline.

        Returns True if the row was transitioned to a terminal state.
        """
        from sqlalchemy import select

        from learning_platform.infrastructure.persistence.models.book_process import (
            BookProcessRow,
        )
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )

        repo = DocumentProcessRepository(session)
        # Prefer direct linkage via document_process_id
        stmt = select(BookProcessRow).where(
            BookProcessRow.document_process_id == row.id  # type: ignore[attr-defined]
        )
        book_row = (await session.execute(stmt)).scalars().first()

        # Legacy fallback: try reverse-join via document id
        if book_row is None:
            # No direct book row — check if any book row exists for this document
            # via the legacy source==abs_path join. If none, mark failed so user can retry.
            # We do not auto-complete without evidence of a completed book.
            await repo.mark_failed(row, "Book pipeline did not create book entry; please retry")
            _LOG.warning(
                "Reconciled stuck document_process %s -> failed (no book_process entry)",
                getattr(row, "id", None),
            )
            return True

        if book_row.status == "completed":
            await repo.mark_completed(row)
            _LOG.info(
                "Reconciled stuck document_process %s -> completed (book %s completed)",
                getattr(row, "id", None),
                book_row.id,
            )
            return True
        if book_row.status == "failed":
            await repo.mark_failed(row, book_row.error_message or "BookPipeline failed")
            _LOG.warning(
                "Reconciled stuck document_process %s -> failed (book %s failed)",
                getattr(row, "id", None),
                book_row.id,
            )
            return True
        # book is pending/processing — still owned by BookProcessPoller
        return False

    async def _try_process(self, row: object) -> None:
        """Run the pipeline on a single ``DocumentProcessRow``.

        State transitions:

        * ``pending`` → ``processing`` (primary pipeline success; waits on BookPipeline)
        * ``pending`` → ``processing`` → ``pending`` + retry (failure, retries remain)
        * ``pending`` → ``processing`` → ``failed`` (failure, max retries exceeded)
        """
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )

        proc = row  # type: ignore[var-annotated]
        proc_id = getattr(proc, "id", None)
        if not isinstance(proc_id, UUID):
            return

        async with self._session_factory() as session:
            repo = DocumentProcessRepository(session)
            # Re-fetch within this session to ensure clean state
            proc = await repo.find_by_id(proc_id)
            if proc is None or proc.status != "pending":
                return

            await repo.mark_processing(proc)
            await session.commit()

        try:
            async with self._session_factory() as session:
                await self._service.process(
                    proc.abs_path,
                    session=session,
                    document_process_id=proc_id,
                    dedupe_by_source=False,
                )
        except Exception:
            _LOG.exception("Processing failed: %s", proc.abs_path)
            async with self._session_factory() as session:
                repo = DocumentProcessRepository(session)
                proc = await repo.find_by_id(proc_id)
                if proc is None:
                    return
                if proc.retry_count + 1 >= proc.max_retries:
                    await repo.mark_failed(
                        proc,
                        proc.error_message or "Max retries exceeded",
                    )
                    _LOG.warning(
                        "Document failed after %d retries: %s",
                        proc.max_retries,
                        proc.abs_path,
                    )
                else:
                    await repo.mark_retry(
                        proc,
                        proc.error_message or "Pipeline error, will retry",
                    )
                    _LOG.info(
                        "Retry %d/%d for %s",
                        proc.retry_count,
                        proc.max_retries,
                        proc.abs_path,
                    )
                await session.commit()
            return

        _LOG.info(
            "Primary pipeline completed for process_id=%s path=%s; awaiting book pipeline",
            proc_id,
            proc.abs_path,
        )


class BookProcessPoller:
    """Picks up pending ``lp_book_process`` entries and runs ``BookPipeline``.

    State machine::

        lp_book_process (status=pending)
                │
                ▼
            processing
                │
           ┌────┴────┐
           ▼         ▼
      completed  failed (< max)
                     │
                     └──→ pending (retry+1)
    """

    def __init__(
        self,
        session_factory: async_sessionmaker,
        poll_interval: int = BOOK_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._poll_interval = poll_interval
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._processing_recovery_done = False
        self._process_lock = asyncio.Lock()

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def start(self) -> None:
        _LOG.info(
            "BookProcessPoller started (interval=%ds)",
            self._poll_interval,
        )
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        _LOG.info("BookProcessPoller stopping...")
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        """Main polling loop."""
        while not self._stop_event.is_set():
            try:
                await self._process_pending()
            except Exception:
                _LOG.exception("BookProcessPoller iteration failed")
            await asyncio.sleep(self._poll_interval)

    # ── Process pending entries ─────────────────────────────────────────────

    async def _process_pending(self) -> None:
        """Pick up pending book_process entries and assemble books."""
        from learning_platform.infrastructure.persistence.repositories.book_process import (
            BookProcessRepository,
        )

        async with self._process_lock:
            if not self._processing_recovery_done:
                await self._recover_processing_rows_after_restart()

        await self._reconcile_stuck_documents()

        async with self._session_factory() as session:
            repo = BookProcessRepository(session)
            pending = await repo.find_pending()

        for row in pending:
            await self._try_process(row)

    async def _recover_processing_rows_after_restart(self) -> None:
        """Requeue book_process rows stuck in processing after a kill/restart."""
        from learning_platform.infrastructure.persistence.repositories.book_process import (
            BookProcessRepository,
        )

        recovered = 0
        async with self._session_factory() as session:
            repo = BookProcessRepository(session)
            processing = await repo.find_processing()
            for row in processing:
                await repo.requeue_processing_after_restart(
                    row, "Recovered book_process row after restart"
                )
                # Also mark the associated document_process as pending retry
                doc_row = None
                doc_id = getattr(row, "document_process_id", None)
                if doc_id is not None:
                    try:
                        from learning_platform.infrastructure.persistence.repositories.document_process import (
                            DocumentProcessRepository,
                        )

                        doc_repo = DocumentProcessRepository(session)
                        doc_row = await doc_repo.find_by_id(UUID(str(doc_id)))
                    except Exception:
                        doc_row = None
                if doc_row is None:
                    # Legacy fallback
                    try:
                        from learning_platform.infrastructure.persistence.repositories.document_process import (
                            DocumentProcessRepository as _DPR,
                        )

                        _doc_repo = _DPR(session)
                        doc_uuid = None
                        try:
                            doc_uuid = UUID(str(row.document_id))
                        except Exception:
                            doc_uuid = None
                        if doc_uuid is not None:
                            doc_row = await _doc_repo.find_latest_by_document_id(doc_uuid)
                    except Exception:
                        doc_row = None
                if doc_row is not None and doc_row.status == "processing":
                    try:
                        from learning_platform.infrastructure.persistence.repositories.document_process import (
                            DocumentProcessRepository as _DPR3,
                        )

                        _dr = _DPR3(session)
                        # Re-fetch to ensure attached
                        _dr_row = await _dr.find_by_id(doc_row.id)
                        if _dr_row is not None:
                            await _dr.mark_book_pending(
                                _dr_row, "Book pipeline interrupted; will retry"
                            )
                    except Exception:
                        pass
                recovered += 1
            if recovered:
                await session.commit()
        self._processing_recovery_done = True
        if recovered:
            _LOG.info("BookProcessPoller recovered %d in-flight rows", recovered)

    async def _reconcile_stuck_documents(self) -> None:
        """Mark document_process rows stuck on book pipeline as terminal when book is done."""
        from sqlalchemy import select

        from learning_platform.infrastructure.persistence.models.book_process import (
            BookProcessRow,
        )
        from learning_platform.infrastructure.persistence.models.document_process import (
            DocumentProcessRow,
        )
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )

        async with self._session_factory() as session:
            doc_repo = DocumentProcessRepository(session)
            stmt = select(DocumentProcessRow).where(
                DocumentProcessRow.status == "processing",
                DocumentProcessRow.last_completed_stage == "pipeline",
            )
            rows = list((await session.execute(stmt)).scalars().all())
            if not rows:
                return
            reconciled = 0
            for row in rows:
                b_stmt = select(BookProcessRow).where(BookProcessRow.document_process_id == row.id)  # type: ignore[attr-defined]
                book_row = (await session.execute(b_stmt)).scalars().first()
                if book_row is None:
                    continue
                if book_row.status == "completed":
                    await doc_repo.mark_completed(row)
                    reconciled += 1
                elif book_row.status == "failed":
                    await doc_repo.mark_failed(row, book_row.error_message or "BookPipeline failed")
                    reconciled += 1
            if reconciled:
                await session.commit()
                _LOG.info("BookProcessPoller reconciled %d stuck document_process rows", reconciled)

    async def _try_process(self, row: object) -> None:
        """Run BookPipeline on a single ``BookProcessRow``."""
        from learning_platform.infrastructure.persistence.repositories.book_process import (
            BookProcessRepository,
        )
        from learning_platform.infrastructure.persistence.repositories.document_process import (
            DocumentProcessRepository,
        )
        from learning_platform.pipeline.book_pipeline import BookPipeline

        proc = row  # type: ignore[var-annotated]

        async with self._session_factory() as session:
            repo = BookProcessRepository(session)
            proc = await repo.find_by_id(proc.id)  # type: ignore[attr-defined]
            if proc is None or proc.status != "pending":
                return

            await repo.mark_processing(proc)
            await session.commit()

        try:
            async with self._session_factory() as session:
                book_pipeline = BookPipeline(session)
                _raw_dpid = getattr(proc, "document_process_id", None)
                _dpid: UUID | None = None
                if _raw_dpid is not None:
                    try:
                        _dpid = UUID(str(_raw_dpid))
                    except Exception:
                        _dpid = None
                await book_pipeline.run(proc.document_id, document_process_id=_dpid)
                await session.commit()
        except Exception as _book_exc:
            _raw_dpid2 = getattr(proc, "document_process_id", None)
            _dpid2: UUID | None = None
            if _raw_dpid2 is not None:
                try:
                    _dpid2 = UUID(str(_raw_dpid2))
                except Exception:
                    _dpid2 = None
            if _dpid2 is not None:
                try:
                    async with self._session_factory() as session:
                        from learning_platform.infrastructure.persistence.models.pipeline_log import (
                            PipelineLogRow,
                        )
                        from pathlib import Path as _Path

                        src_label = str(proc.document_id)
                        _src_full: str | None = None
                        _src_type: str | None = None
                        try:
                            from learning_platform.infrastructure.persistence.repositories.document_process import (
                                DocumentProcessRepository as _DPR2,
                            )

                            async with self._session_factory() as _s:
                                _r = _DPR2(_s)
                                _rw = await _r.find_by_id(_dpid2)
                                if _rw is not None:
                                    src_label = _Path(_rw.abs_path).name if _rw.abs_path else _rw.source
                                    _src_full = _rw.abs_path
                                    _src_type = getattr(_rw, "source_type", None)
                        except Exception:
                            pass
                        session.add(
                            PipelineLogRow(
                                source=src_label,
                                source_full=_src_full,
                                source_type=_src_type,
                                stage="book",
                                output=str(_book_exc)[:1024],
                                result="error",
                                document_process_id=_dpid2,
                            )
                        )
                        await session.commit()
                except Exception:
                    _LOG.exception("Failed to persist book failure log for %s", proc.document_id)
            _LOG.exception("Book assembly failed for document %s", proc.document_id)
            async with self._session_factory() as session:
                repo = BookProcessRepository(session)
                doc_proc_repo = DocumentProcessRepository(session)
                proc = await repo.find_by_id(proc.id)  # type: ignore[attr-defined]
                if proc is None:
                    return

                doc_proc_row = None
                doc_proc_id = getattr(proc, "document_process_id", None)
                if doc_proc_id is not None:
                    try:
                        doc_proc_row = await doc_proc_repo.find_by_id(UUID(str(doc_proc_id)))
                    except Exception:
                        doc_proc_row = None
                if doc_proc_row is None:
                    doc_uuid = None
                    try:
                        doc_uuid = UUID(proc.document_id)
                    except Exception:
                        doc_uuid = None
                    if doc_uuid is not None:
                        doc_proc_row = await doc_proc_repo.find_latest_by_document_id(doc_uuid)
                        if doc_proc_row is not None:
                            _LOG.warning(
                                "BookProcessPoller: resolved document_process via legacy "
                                "find_latest_by_document_id for document %s",
                                proc.document_id,
                            )

                if proc.retry_count + 1 >= proc.max_retries:
                    await repo.mark_failed(proc, "Max retries exceeded")
                    if doc_proc_row is not None:
                        await doc_proc_repo.mark_failed(
                            doc_proc_row,
                            "BookPipeline failed: max retries exceeded",
                        )
                    _LOG.warning(
                        "Book assembly failed after %d retries for document %s",
                        proc.max_retries,
                        proc.document_id,
                    )
                else:
                    await repo.mark_retry(proc, "BookPipeline error, will retry")
                    if doc_proc_row is not None:
                        await doc_proc_repo.mark_book_pending(
                            doc_proc_row,
                            "BookPipeline error, will retry",
                        )
                    _LOG.info(
                        "Retry %d/%d for document %s",
                        proc.retry_count,
                        proc.max_retries,
                        proc.document_id,
                    )
                await session.commit()
            return

        async with self._session_factory() as session:
            repo = BookProcessRepository(session)
            doc_proc_repo = DocumentProcessRepository(session)
            proc = await repo.find_by_id(proc.id)  # type: ignore[attr-defined]
            if proc is not None:
                await repo.mark_completed(proc)

                doc_proc_row = None
                doc_proc_id = getattr(proc, "document_process_id", None)
                if doc_proc_id is not None:
                    try:
                        doc_proc_row = await doc_proc_repo.find_by_id(UUID(str(doc_proc_id)))
                    except Exception:
                        doc_proc_row = None
                if doc_proc_row is None:
                    doc_uuid = None
                    try:
                        doc_uuid = UUID(proc.document_id)
                    except Exception:
                        doc_uuid = None
                    if doc_uuid is not None:
                        doc_proc_row = await doc_proc_repo.find_latest_by_document_id(doc_uuid)
                        if doc_proc_row is not None:
                            _LOG.warning(
                                "BookProcessPoller: resolved document_process via legacy "
                                "find_latest_by_document_id for document %s",
                                proc.document_id,
                            )
                if doc_proc_row is not None:
                    await doc_proc_repo.mark_completed(doc_proc_row)
                    # Persist book success event
                    try:
                        from learning_platform.infrastructure.persistence.models.pipeline_log import (
                            PipelineLogRow,
                        )
                        from pathlib import Path as _Path

                        src_label = (
                            _Path(doc_proc_row.abs_path).name
                            if doc_proc_row.abs_path
                            else doc_proc_row.source
                        )
                        session.add(
                            PipelineLogRow(
                                source=src_label,
                                source_full=doc_proc_row.abs_path,
                                source_type=getattr(doc_proc_row, "source_type", None),
                                stage="book",
                                output=f"book completed for document {proc.document_id}",
                                result="success",
                                document_process_id=doc_proc_row.id,
                            )
                        )
                    except Exception:
                        _LOG.exception("Failed to persist book success log")
                else:
                    _LOG.warning(
                        "BookProcessPoller: completed book for document %s but could not "
                        "resolve document_process row",
                        proc.document_id,
                    )

                await session.commit()
                _LOG.info(
                    "Book assembly completed for document %s",
                    proc.document_id,
                )


class AgentProcessPoller:
    """Picks up pending ``lp_agent_process`` entries and runs ``AgentPipeline``.

    Extra behaviours over BookProcessPoller:

    1. **LLM gateway probe** — before processing any rows, probes the configured
       LLM endpoint via its models-list endpoint. If unavailable, waits using a
       triangular backoff schedule (30 s → 180 s → 30 s → …) and skips
       processing until the gateway recovers.

    2. **Dedup** — if multiple ``lp_agent_process`` rows exist for the same
       document_id, only the row with the highest id (latest enqueued) is
       processed. Older rows are marked ``cancelled``.

    3. **Partial failure** — if the orchestrator raises
       ``AgentPipelinePartialFailureError``, the row is retried. On each retry
       the orchestrator skips already-completed lessons; sub-agents skip lessons
       for which they already have a completion marker.

    State machine::

        lp_agent_process (status=pending)
                │
                ▼
            processing
                │
           ┌────┴────┐
           ▼         ▼
       completed  failed (< max)
                      │
                      └──→ pending (retry+1)
    """

    def __init__(
        self,
        session_factory: async_sessionmaker,
        poll_interval: int = AGENT_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._poll_interval = poll_interval
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._processing_recovery_done = False
        self._process_lock = asyncio.Lock()
        from learning_platform.agents.llm.triangular_backoff import TriangularBackoff

        self._backoff = TriangularBackoff()
        self._gateway_was_available: bool = True  # assume up on first start

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def start(self) -> None:
        _LOG.info(
            "AgentProcessPoller started (interval=%ds)",
            self._poll_interval,
        )
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        _LOG.info("AgentProcessPoller stopping...")
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        """Main polling loop with LLM gateway probe and triangular backoff."""
        from learning_platform.agents.llm.adapter import LLMFactory
        from learning_platform.config import get_settings

        while not self._stop_event.is_set():
            settings = get_settings()
            available = await LLMFactory.probe_available(settings)

            if not available:
                wait = self._backoff.next()
                _LOG.warning(
                    "AgentProcessPoller: LLM gateway unavailable; "
                    "next check in %ds (provider=%s base_url=%s)",
                    wait,
                    settings.llm_provider,
                    settings.llm_base_url,
                )
                self._gateway_was_available = False
                await asyncio.sleep(wait)
                continue

            # Gateway is available
            if not self._gateway_was_available:
                _LOG.info("AgentProcessPoller: LLM gateway recovered; resuming processing")
                self._backoff.reset()
            self._gateway_was_available = True

            try:
                await self._process_pending()
            except Exception:
                _LOG.exception("AgentProcessPoller iteration failed")

            await asyncio.sleep(self._poll_interval)

    # ── Process pending entries ─────────────────────────────────────────────

    async def _process_pending(self) -> None:
        """Pick up pending agent_process entries and run AgentPipeline."""
        from learning_platform.infrastructure.persistence.repositories.agent_process import (
            AgentProcessRepository,
        )

        async with self._process_lock:
            if not self._processing_recovery_done:
                await self._recover_processing_rows_after_restart()

        async with self._session_factory() as session:
            repo = AgentProcessRepository(session)
            pending = await repo.find_pending()

        for row in pending:
            await self._try_process(row)

    async def _recover_processing_rows_after_restart(self) -> None:
        """Requeue agent_process rows stuck in processing after a kill/restart."""
        from learning_platform.infrastructure.persistence.repositories.agent_process import (
            AgentProcessRepository,
        )

        recovered = 0
        async with self._session_factory() as session:
            repo = AgentProcessRepository(session)
            processing = await repo.find_processing()
            for row in processing:
                await repo.requeue_processing_after_restart(
                    row, "Recovered agent_process row after restart"
                )
                recovered += 1
            if recovered:
                await session.commit()
        self._processing_recovery_done = True
        if recovered:
            _LOG.info("AgentProcessPoller recovered %d in-flight rows", recovered)

    async def _try_process(self, row: object) -> None:
        """Run AgentPipeline on a single ``AgentProcessRow``."""
        from learning_platform.infrastructure.persistence.repositories.agent_process import (
            AgentProcessRepository,
        )
        from learning_platform.pipeline.agent_pipeline import (
            AgentPipeline,
            AgentPipelinePartialFailureError,
        )

        proc = row  # type: ignore[var-annotated]

        async with self._session_factory() as session:
            repo = AgentProcessRepository(session)
            proc = await repo.find_by_id(proc.id)  # type: ignore[attr-defined]
            if proc is None or proc.status != "pending":
                return

            # ── Dedup: only run the latest row for this document ──────────
            latest_id = await repo.find_latest_id_by_document_id(proc.document_id)
            if latest_id is not None and proc.id != latest_id:
                await repo.mark_cancelled(
                    proc,
                    f"Superseded by a newer agent_process row (id={latest_id}) "
                    f"for document {proc.document_id}",
                )
                await session.commit()
                _LOG.info(
                    "AgentProcessPoller: cancelled superseded row id=%s "
                    "for document %s (latest_id=%s)",
                    proc.id,
                    proc.document_id,
                    latest_id,
                )
                return

            await repo.mark_processing(proc)
            await session.commit()

        proc_id: UUID = proc.id  # type: ignore[attr-defined]
        document_id: UUID = proc.document_id  # type: ignore[attr-defined]

        try:
            async with self._session_factory() as session:
                agent_pipeline = AgentPipeline(session)
                await agent_pipeline.run(
                    document_id,
                    agent_process_id=proc_id,
                )
                await session.commit()
        except AgentPipelinePartialFailureError:
            # Partial failure — some lessons failed; retry so only failed
            # lessons + their missing agents rerun.
            _LOG.warning(
                "AgentProcessPoller: partial failure for document %s "
                "(proc_id=%s); scheduling retry",
                document_id,
                proc_id,
            )
            async with self._session_factory() as session:
                repo = AgentProcessRepository(session)
                proc = await repo.find_by_id(proc_id)
                if proc is None:
                    return
                if proc.retry_count + 1 >= proc.max_retries:
                    await repo.mark_failed(proc, "Max retries exceeded after partial failures")
                    _LOG.warning(
                        "Agent pipeline exhausted retries for document %s",
                        document_id,
                    )
                else:
                    await repo.mark_retry(proc, "Partial failure; will retry failed lessons")
                    _LOG.info(
                        "Retry %d/%d for document %s",
                        proc.retry_count + 1,
                        proc.max_retries,
                        document_id,
                    )
                await session.commit()
            return
        except Exception:
            _LOG.exception("Agent pipeline failed for document %s", document_id)
            async with self._session_factory() as session:
                repo = AgentProcessRepository(session)
                proc = await repo.find_by_id(proc_id)
                if proc is None:
                    return
                if proc.retry_count + 1 >= proc.max_retries:
                    await repo.mark_failed(proc, "Max retries exceeded")
                    _LOG.warning(
                        "Agent pipeline failed after %d retries for document %s",
                        proc.max_retries,
                        document_id,
                    )
                else:
                    await repo.mark_retry(proc, "AgentPipeline error, will retry")
                    _LOG.info(
                        "Retry %d/%d for document %s",
                        proc.retry_count + 1,
                        proc.max_retries,
                        document_id,
                    )
                await session.commit()
            return

        async with self._session_factory() as session:
            repo = AgentProcessRepository(session)
            proc = await repo.find_by_id(proc_id)
            if proc is not None:
                await repo.mark_completed(proc)
                await session.commit()
                _LOG.info(
                    "Agent pipeline completed for document %s",
                    document_id,
                )
