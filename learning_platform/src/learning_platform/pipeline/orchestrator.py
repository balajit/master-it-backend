"""Pipeline orchestrator — composes stages into a sequential processing chain.

The orchestrator accepts all stage dependencies via constructor injection
(Dependency Inversion).  Each stage execution is wrapped with:

* **Logging** — progress is logged at INFO level.
* **Events** — ``PipelineEvent`` instances are published before and after
  every stage call via the ``EventBus``.
* **Retries** — each stage call can be wrapped with a ``RetryPolicy``.
  Failures trigger automatic retry with exponential backoff.
* **Plugins** — registered ``PipelinePlugin`` instances receive every
  event and can react (metrics, validation, side-effects).

Page-based pipeline:
    Parser → DocumentEnvelope
    DocumentLoop (per document):
        Normalizer → CanonicalDocument
        build_page_contexts → list[PageContext]
        Enricher.enrich_pages → pages (annotations populated)
        UnitBuilder.build_pages → units (from page-level headings)
        ConceptExtractor.extract_pages → ConceptMap (from page-level text)
        GraphBuilder → KnowledgeGraph
        SequenceBuilder → StudyPlan
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

from learning_platform.models.document import DocumentEnvelope
from learning_platform.pipeline.document_loop import (
    DocumentLoop,
    LoopDocumentOutput,
    LoopRunContext,
)
from learning_platform.pipeline.event_bus import EventBus, SimpleEventBus
from learning_platform.pipeline.events import EventType, PipelineEvent
from learning_platform.pipeline.plugins import PluginRegistry
from learning_platform.pipeline.retry import (
    RetryPolicy,
    RetryResult,
    with_retry,
    with_retry_async,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from learning_platform.models.annotation import Annotation
    from learning_platform.models.concept import ConceptMap
    from learning_platform.models.document import CanonicalDocument
    from learning_platform.models.knowledge_graph import KnowledgeGraph
    from learning_platform.models.learning_unit import LearningUnit
    from learning_platform.models.page_context import PageContext
    from learning_platform.models.sequence import StudyPlan
    from learning_platform.pipeline.base import (
        AbstractParser,
        ConceptExtractor,
        KnowledgeGraphBuilder,
        LearningSequenceBuilder,
        LearningUnitBuilder,
        SemanticEnricher,
        StructuralNormalizer,
    )

_LOG = logging.getLogger(__name__)

_RESUME_START_STAGES: tuple[str, ...] = (
    "parser",
    "page_grouping",
    "graph_builder",
    "sequence_builder",
)


@dataclass(frozen=True)
class PipelineResult:
    """Complete output of the processing pipeline.

    The aggregate fields (``document``, ``units``, ``concepts``, ``graph``,
    ``study_plan``, ``pages``, ``annotations``) describe the *primary*
    document — the one whose source maps to the requested document id.  When
    the parser produced an envelope with several documents, every
    sub-document's full output is carried in ``documents`` so the persistence
    layer can write one ``lp_documents`` row per sub-document.
    """

    document: CanonicalDocument
    annotations: list[Annotation]
    units: list[LearningUnit]
    concepts: ConceptMap
    graph: KnowledgeGraph
    study_plan: StudyPlan
    pages: list[PageContext] = field(default_factory=list)
    events: list[PipelineEvent] = field(default_factory=list)
    retry_results: dict[str, RetryResult] = field(default_factory=dict)
    documents: list[LoopDocumentOutput] = field(default_factory=list)


@dataclass
class _RunState:
    """Mutable state scoped to a single pipeline execution."""

    pipeline_id: UUID
    events: list[PipelineEvent] = field(default_factory=list)
    retry_results: dict[str, RetryResult] = field(default_factory=dict)


class PipelineOrchestrator:
    """Composes pipeline stages and executes them in order.

    All stage dependencies are injected via the constructor.
    No concrete implementations are imported here — only Protocols.
    """

    def __init__(
        self,
        parser: AbstractParser,
        normalizer: StructuralNormalizer,
        enricher: SemanticEnricher,
        unit_builder: LearningUnitBuilder,
        concept_extractor: ConceptExtractor,
        graph_builder: KnowledgeGraphBuilder,
        sequence_builder: LearningSequenceBuilder,
        event_bus: EventBus | None = None,
        plugin_registry: PluginRegistry | None = None,
        retry_policy: RetryPolicy | None = None,
        document_loop: DocumentLoop | None = None,
        url_source: Any | None = None,  # deprecated, ignored
    ) -> None:
        self._parser = parser
        self._normalizer = normalizer
        self._enricher = enricher
        self._unit_builder = unit_builder
        self._concept_extractor = concept_extractor
        self._graph_builder = graph_builder
        self._sequence_builder = sequence_builder
        self._event_bus = event_bus or SimpleEventBus()
        self._plugin_registry = plugin_registry or PluginRegistry()
        self._retry_policy = retry_policy
        self._url_source = url_source  # deprecated: kept for tests, not used in production
        self._loop = document_loop or DocumentLoop(
            normalizer=normalizer,
            enricher=enricher,
            unit_builder=unit_builder,
            concept_extractor=concept_extractor,
            graph_builder=graph_builder,
            sequence_builder=sequence_builder,
            event_bus=self._event_bus,
            plugin_registry=self._plugin_registry,
            retry_policy=retry_policy,
        )

    @staticmethod
    def _is_http_url(source: str) -> bool:
        """Return True when *source* looks like an http(s) URL. Deprecated."""
        parsed = urlparse(source)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)

    def _resolve_source(self, source: str) -> str:
        """Map URL to local path via url_source if configured. Deprecated."""
        if self._url_source is None or not self._is_http_url(source):
            return source
        return self._url_source.scrape_to_pdf(source)

    def run(self, source: str) -> PipelineResult:
        """Execute the full pipeline from source file to study plan.

        ``source`` may be a local file path or an http(s) URL. URL sources
        are handled directly by the parser (``UrlAwareParser`` →
        ``playwright_bs_parser``) when ``url_source`` is None.

        The parser produces a ``DocumentEnvelope``; the ``DocumentLoop`` runs
        the page-based sub-flow (normalizer through sequence builder) once per
        contained document.  The returned ``PipelineResult`` carries the
        primary document's output in its aggregate fields and every
        sub-document's output in ``documents``.
        """
        run_state = _RunState(pipeline_id=uuid4())
        collector = self._make_event_collector(run_state)
        self._event_bus.subscribe(collector)

        self._emit(
            EventType.PIPELINE_STARTED, "pipeline", {"source": source}, run_state.pipeline_id
        )
        _LOG.info("Pipeline started: %s", source)
        pipeline_start = time.monotonic()

        try:
            parser_source = self._resolve_source(source)
            envelope = self._run_parser_stage(parser_source, run_state)

            loop_ctx = LoopRunContext(pipeline_id=run_state.pipeline_id)
            documents = self._loop.run(envelope, loop_ctx)

            primary = self._select_primary(documents, source)
            pages, units, concepts, graph, study_plan = (
                primary.pages,
                primary.units,
                primary.concepts,
                primary.graph,
                primary.study_plan,
            )

            elapsed = time.monotonic() - pipeline_start
            self._emit(
                EventType.PIPELINE_COMPLETED,
                "pipeline",
                {
                    "pages": len(pages),
                    "units": len(units),
                    "concepts": len(concepts.concepts),
                    "graph_nodes": len(graph.nodes),
                    "lessons": study_plan.total_lessons,
                    "documents": len(documents),
                    "elapsed_seconds": elapsed,
                },
                run_state.pipeline_id,
            )

            _LOG.info(
                "Pipeline complete: %d documents, %d pages, %d units, %d concepts, "
                "%d graph nodes, %d lessons",
                len(documents),
                len(pages),
                len(units),
                len(concepts.concepts),
                len(graph.nodes),
                study_plan.total_lessons,
            )

            return PipelineResult(
                document=primary.document,
                annotations=primary.annotations,
                units=units,
                concepts=concepts,
                graph=graph,
                study_plan=study_plan,
                pages=pages,
                events=list(run_state.events),
                retry_results=dict(run_state.retry_results),
                documents=documents,
            )

        except Exception as exc:
            self._emit(
                EventType.PIPELINE_FAILED,
                "pipeline",
                {"error": str(exc)},
                run_state.pipeline_id,
            )
            raise
        finally:
            self._event_bus.unsubscribe(collector)

    async def run_async(self, source: str) -> PipelineResult:
        """Async variant of ``run`` using non-blocking retries and stage execution.

        Parameters
        ----------
        source:
            Input file path.
        start_stage:
            Resume entry stage. Supported values are
            ``parser``, ``page_grouping``, ``graph_builder``, and
            ``sequence_builder``.
        resume_document:
            Normalized document checkpoint for resume runs.
        resume_units:
            Unit checkpoint for graph/sequence resume runs.
        resume_annotations:
            Annotation checkpoint for graph/sequence resume runs.
        resume_concepts:
            Concept checkpoint for graph/sequence resume runs.
        resume_graph:
            Graph checkpoint for sequence-only resume runs.
        checkpoint_hook:
            Optional callback invoked after key checkpoints are produced.
        """
        return await self._run_async_internal(source)

    async def run_async_resumable(
        self,
        source: str,
        *,
        start_stage: str = "parser",
        resume_document: CanonicalDocument | None = None,
        resume_units: list[LearningUnit] | None = None,
        resume_annotations: list[Annotation] | None = None,
        resume_concepts: ConceptMap | None = None,
        resume_graph: KnowledgeGraph | None = None,
        checkpoint_hook: (Callable[[str, dict[str, Any]], Awaitable[None] | None] | None) = None,
    ) -> PipelineResult:
        """Run asynchronously with optional stateful resume checkpoints."""
        return await self._run_async_internal(
            source,
            start_stage=start_stage,
            resume_document=resume_document,
            resume_units=resume_units,
            resume_annotations=resume_annotations,
            resume_concepts=resume_concepts,
            resume_graph=resume_graph,
            checkpoint_hook=checkpoint_hook,
        )

    async def _run_async_internal(
        self,
        source: str,
        *,
        start_stage: str = "parser",
        resume_document: CanonicalDocument | None = None,
        resume_units: list[LearningUnit] | None = None,
        resume_annotations: list[Annotation] | None = None,
        resume_concepts: ConceptMap | None = None,
        resume_graph: KnowledgeGraph | None = None,
        checkpoint_hook: (Callable[[str, dict[str, Any]], Awaitable[None] | None] | None) = None,
    ) -> PipelineResult:
        """Internal async runner shared by fresh and resumable paths."""
        if start_stage not in _RESUME_START_STAGES:
            allowed = ", ".join(_RESUME_START_STAGES)
            raise ValueError(f"Unsupported start_stage '{start_stage}'. Allowed: {allowed}")

        run_state = _RunState(pipeline_id=uuid4())
        collector = self._make_event_collector(run_state)
        self._event_bus.subscribe(collector)

        self._emit(
            EventType.PIPELINE_STARTED, "pipeline", {"source": source}, run_state.pipeline_id
        )
        _LOG.info("Pipeline started: %s", source)
        pipeline_start = time.monotonic()

        try:
            loop_ctx = LoopRunContext(pipeline_id=run_state.pipeline_id)

            if start_stage == "parser":
                parser_source = await asyncio.to_thread(self._resolve_source, source)
                envelope = await self._run_parser_stage_async(parser_source, run_state)
                documents = await self._loop.run_async(
                    envelope,
                    loop_ctx,
                    checkpoint_hook=checkpoint_hook,
                )
            else:
                if resume_document is None:
                    raise ValueError(f"resume_document is required when start_stage={start_stage}")
                documents = [
                    await self._loop.run_async_resumable(
                        resume_document,
                        loop_ctx,
                        start_stage=start_stage,
                        resume_units=resume_units,
                        resume_annotations=resume_annotations,
                        resume_concepts=resume_concepts,
                        resume_graph=resume_graph,
                        checkpoint_hook=checkpoint_hook,
                    )
                ]

            primary = self._select_primary(documents, source)
            pages, units, concepts, graph, study_plan = (
                primary.pages,
                primary.units,
                primary.concepts,
                primary.graph,
                primary.study_plan,
            )

            elapsed = time.monotonic() - pipeline_start
            self._emit(
                EventType.PIPELINE_COMPLETED,
                "pipeline",
                {
                    "pages": len(pages),
                    "units": len(units),
                    "concepts": len(concepts.concepts),
                    "graph_nodes": len(graph.nodes),
                    "lessons": study_plan.total_lessons,
                    "documents": len(documents),
                    "elapsed_seconds": elapsed,
                },
                run_state.pipeline_id,
            )

            _LOG.info(
                "Pipeline complete: %d documents, %d pages, %d units, %d concepts, "
                "%d graph nodes, %d lessons",
                len(documents),
                len(pages),
                len(units),
                len(concepts.concepts),
                len(graph.nodes),
                study_plan.total_lessons,
            )

            return PipelineResult(
                document=primary.document,
                annotations=primary.annotations,
                units=units,
                concepts=concepts,
                graph=graph,
                study_plan=study_plan,
                pages=pages,
                events=list(run_state.events),
                retry_results=dict(run_state.retry_results),
                documents=documents,
            )

        except Exception as exc:
            self._emit(
                EventType.PIPELINE_FAILED,
                "pipeline",
                {"error": str(exc)},
                run_state.pipeline_id,
            )
            raise
        finally:
            self._event_bus.unsubscribe(collector)

    def _run_parser_stage(self, parser_source: str, run_state: _RunState) -> DocumentEnvelope:
        """Run the parser stage (the only stage outside the document loop)."""
        self._emit(
            EventType.STAGE_STARTED,
            "parser",
            {"stage": "parser"},
            run_state.pipeline_id,
        )
        _LOG.info("Stage: parser — started")
        stage_start = time.monotonic()

        if self._retry_policy is not None and self._retry_policy.max_retries > 0:
            retrier = with_retry(
                self._parser.parse,
                policy=self._retry_policy,
                stage_name="parser",
                event_fn=self._event_bus.publish,
                pipeline_id=run_state.pipeline_id,
            )
            result: RetryResult = retrier(parser_source)
            run_state.retry_results["parser"] = result

            if result.error is not None:
                self._emit(
                    EventType.STAGE_FAILED,
                    "parser",
                    {
                        "error": str(result.error),
                        "attempts": result.attempts,
                        "elapsed_seconds": result.total_seconds,
                    },
                    run_state.pipeline_id,
                )
                raise result.error

            value = result.value
        else:
            value = self._parser.parse(parser_source)

        elapsed = time.monotonic() - stage_start
        self._emit(
            EventType.STAGE_COMPLETED,
            "parser",
            {"elapsed_seconds": elapsed},
            run_state.pipeline_id,
        )
        _LOG.info("Stage: parser — completed in %.3fs", elapsed)

        envelope = self._coerce_envelope(value)
        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "Stage: parser — output stats: documents=%d, nodes_per_document=%s",
                len(envelope.documents),
                [len(doc.nodes) for doc in envelope.documents],
            )
        return envelope

    async def _run_parser_stage_async(
        self, parser_source: str, run_state: _RunState
    ) -> DocumentEnvelope:
        """Run the parser stage asynchronously with non-blocking retries."""
        self._emit(
            EventType.STAGE_STARTED,
            "parser",
            {"stage": "parser"},
            run_state.pipeline_id,
        )
        _LOG.info("Stage: parser — started")
        stage_start = time.monotonic()

        if self._retry_policy is not None and self._retry_policy.max_retries > 0:
            retrier = with_retry_async(
                self._parser.parse,
                policy=self._retry_policy,
                stage_name="parser",
                event_fn=self._event_bus.publish,
                pipeline_id=run_state.pipeline_id,
            )
            result: RetryResult = await retrier(parser_source)
            run_state.retry_results["parser"] = result

            if result.error is not None:
                self._emit(
                    EventType.STAGE_FAILED,
                    "parser",
                    {
                        "error": str(result.error),
                        "attempts": result.attempts,
                        "elapsed_seconds": result.total_seconds,
                    },
                    run_state.pipeline_id,
                )
                raise result.error

            value = result.value
        else:
            value = await asyncio.to_thread(self._parser.parse, parser_source)

        elapsed = time.monotonic() - stage_start
        self._emit(
            EventType.STAGE_COMPLETED,
            "parser",
            {"elapsed_seconds": elapsed},
            run_state.pipeline_id,
        )
        _LOG.info("Stage: parser — completed in %.3fs", elapsed)

        return self._coerce_envelope(value)

    @staticmethod
    def _coerce_envelope(value: Any) -> DocumentEnvelope:
        """Normalize a parser result into a ``DocumentEnvelope``.

        Parsers that still return a bare ``CanonicalDocument`` are wrapped in
        a single-document envelope so the ``DocumentLoop`` can treat every
        parser output uniformly.
        """
        if isinstance(value, DocumentEnvelope):
            return value
        return DocumentEnvelope(documents=[value])

    @staticmethod
    def _select_primary(documents: list[LoopDocumentOutput], source: str) -> LoopDocumentOutput:
        """Pick the sub-document whose source maps to the requested *source*.

        The primary document's output fills ``PipelineResult``'s aggregate
        fields.  For single-document runs this is trivially the only output.
        """
        if len(documents) == 1:
            return documents[0]
        requested = str(Path(source).resolve())
        for output in documents:
            if str(Path(output.document.source).resolve()) == requested:
                return output
        return documents[0]

    def _emit(
        self,
        event_type: EventType,
        stage: str,
        data: dict[str, Any],
        pipeline_id: UUID,
    ) -> None:
        """Create and publish a pipeline event."""
        event = PipelineEvent(
            event_type=event_type,
            stage=stage,
            data=data,
            pipeline_id=pipeline_id,
        )
        self._event_bus.publish(event)
        self._plugin_registry.dispatch(event)

    def _make_event_collector(self, run_state: _RunState) -> Any:
        """Return a run-scoped collector that captures only matching pipeline events."""

        def _capture_event(event: PipelineEvent) -> None:
            if event.pipeline_id != run_state.pipeline_id:
                return
            if event not in run_state.events:
                run_state.events.append(event)

        return _capture_event
