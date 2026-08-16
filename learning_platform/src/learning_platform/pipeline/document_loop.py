"""Document loop component — fans the per-document sub-flow out over an envelope.

After the parser produces a ``DocumentEnvelope``, the loop runs the full
page-based chain once per contained ``CanonicalDocument`` and returns one
``LoopDocumentOutput`` per document::

    Parser → DocumentEnvelope
    DocumentLoop (per document):
        StructuralNormalizer → CanonicalDocument
        build_page_contexts → list[PageContext]
        SemanticEnricher.enrich_pages → list[PageContext]  (annotations populated)
        LearningUnitBuilder.build_pages → list[LearningUnit]
        ConceptExtractor.extract_pages → ConceptMap
        KnowledgeGraphBuilder → KnowledgeGraph
        LearningSequenceBuilder → StudyPlan

The loop owns the stage-execution machinery (events + retries + plugins) so
every sub-document's stages emit ``STAGE_STARTED``/``STAGE_COMPLETED`` events
through the same event bus — persistence and observability keep working as
business-as-usual.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from learning_platform.models.page_context import build_page_contexts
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
    from uuid import UUID

    from learning_platform.models.annotation import Annotation
    from learning_platform.models.concept import ConceptMap
    from learning_platform.models.document import CanonicalDocument, DocumentEnvelope
    from learning_platform.models.knowledge_graph import KnowledgeGraph
    from learning_platform.models.learning_unit import LearningUnit
    from learning_platform.models.page_context import PageContext
    from learning_platform.models.sequence import StudyPlan
    from learning_platform.pipeline.base import (
        ConceptExtractor,
        KnowledgeGraphBuilder,
        LearningSequenceBuilder,
        LearningUnitBuilder,
        SemanticEnricher,
        StructuralNormalizer,
    )

_LOG = logging.getLogger(__name__)


def _stage_stats(stage_name: str, value: Any) -> str:
    """Build a compact statistics string for a stage's output (DEBUG only)."""
    if not _LOG.isEnabledFor(logging.DEBUG):
        return ""
    from collections import Counter

    if stage_name == "normalizer":
        from learning_platform.models.document import CanonicalDocument

        if isinstance(value, CanonicalDocument):
            kinds = Counter(type(n.content).__name__ for n in value.nodes)
            return f"nodes={len(value.nodes)}, types={dict(kinds.most_common())}"
    elif stage_name == "page_grouping":
        from learning_platform.models.page_context import PageContext

        if isinstance(value, list) and all(isinstance(p, PageContext) for p in value):
            nodes = sum(len(p.nodes) for p in value)
            words = sum(len(p.page_text.split()) for p in value)
            return f"pages={len(value)}, nodes={nodes}, words={words}"
    elif stage_name == "enricher":
        from learning_platform.models.page_context import PageContext

        if isinstance(value, list) and all(isinstance(p, PageContext) for p in value):
            annotations = [a for p in value for a in p.annotations]
            kinds = Counter(a.type for a in annotations)
            return (
                f"pages={len(value)}, annotations={len(annotations)}, "
                f"by_type={dict(kinds.most_common())}"
            )
    elif stage_name == "unit_builder":
        from learning_platform.models.learning_unit import LearningUnit

        if isinstance(value, list) and all(isinstance(u, LearningUnit) for u in value):
            kinds = Counter(u.unit_type.value for u in value)
            minutes = sum(u.estimated_study_time_minutes for u in value)
            return (
                f"units={len(value)}, minutes={minutes}, by_type={dict(kinds.most_common())}"
            )
    elif stage_name == "concept_extractor":
        from learning_platform.models.concept import ConceptMap

        if isinstance(value, ConceptMap):
            kinds = Counter(c.category.value for c in value.concepts)
            mentions = sum(c.mention_count for c in value.concepts)
            return (
                f"concepts={len(value.concepts)}, relationships={len(value.relationships)}, "
                f"mentions={mentions}, by_category={dict(kinds.most_common())}"
            )
    elif stage_name == "graph_builder":
        from learning_platform.models.knowledge_graph import KnowledgeGraph, NodeType

        if isinstance(value, KnowledgeGraph):
            kinds = Counter(e.edge_type.value for e in value.edges)
            units = sum(1 for n in value.nodes if n.node_type is NodeType.UNIT)
            concepts = sum(1 for n in value.nodes if n.node_type is NodeType.CONCEPT)
            return (
                f"nodes={len(value.nodes)} ({units} unit, {concepts} concept), "
                f"edges={len(value.edges)}, by_type={dict(kinds.most_common())}"
            )
    elif stage_name == "sequence_builder":
        from learning_platform.models.sequence import StudyPlan

        if isinstance(value, StudyPlan):
            kinds = Counter(l.lesson_type.value for l in value.lessons)
            return (
                f"lessons={len(value.lessons)}, milestones={len(value.milestones)}, "
                f"checkpoints={len(value.checkpoints)}, minutes={value.total_estimated_minutes}, "
                f"by_type={dict(kinds.most_common())}"
            )
    return ""


@dataclass
class LoopRunContext:
    """Run-scoped state shared between the orchestrator and the loop."""

    pipeline_id: UUID
    retry_results: dict[str, RetryResult] = field(default_factory=dict)


@dataclass(frozen=True)
class LoopDocumentOutput:
    """Output of running the sub-flow for a single canonical document.

    ``PipelineResult`` keeps its aggregate fields equal to the *primary*
    document's output and exposes the full per-document breakdown through
    ``PipelineResult.documents`` so the persistence layer can write one
    ``lp_documents`` row (plus artifacts) per sub-document.
    """

    document: CanonicalDocument
    pages: list[PageContext]
    units: list[LearningUnit]
    concepts: ConceptMap
    graph: KnowledgeGraph
    study_plan: StudyPlan
    annotations: list[Annotation]


class DocumentLoop:
    """Runs the page-based sub-flow once per document in an envelope."""

    def __init__(
        self,
        normalizer: StructuralNormalizer,
        enricher: SemanticEnricher,
        unit_builder: LearningUnitBuilder,
        concept_extractor: ConceptExtractor,
        graph_builder: KnowledgeGraphBuilder,
        sequence_builder: LearningSequenceBuilder,
        event_bus: EventBus | None = None,
        plugin_registry: PluginRegistry | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self._normalizer = normalizer
        self._enricher = enricher
        self._unit_builder = unit_builder
        self._concept_extractor = concept_extractor
        self._graph_builder = graph_builder
        self._sequence_builder = sequence_builder
        self._event_bus = event_bus or SimpleEventBus()
        self._plugin_registry = plugin_registry or PluginRegistry()
        self._retry_policy = retry_policy

    # ── Public API ──────────────────────────────────────────────────────────

    def run(
        self,
        envelope: DocumentEnvelope,
        ctx: LoopRunContext,
    ) -> list[LoopDocumentOutput]:
        """Run the full chain synchronously for every document in *envelope*."""
        total = len(envelope.documents)
        outputs: list[LoopDocumentOutput] = []
        for index, document in enumerate(envelope.documents, start=1):
            if _LOG.isEnabledFor(logging.DEBUG):
                _LOG.debug(
                    "Processing document %d/%d: id=%s source=%s nodes=%d",
                    index,
                    total,
                    document.id,
                    document.source,
                    len(document.nodes),
                )
            outputs.append(self._run_document(document, ctx))
        return outputs

    async def run_async(
        self,
        envelope: DocumentEnvelope,
        ctx: LoopRunContext,
        checkpoint_hook: (Callable[[str, dict[str, Any]], Awaitable[None] | None] | None) = None,
    ) -> list[LoopDocumentOutput]:
        """Run the full chain asynchronously for every document in *envelope*."""
        outputs: list[LoopDocumentOutput] = []
        total = len(envelope.documents)
        for index, document in enumerate(envelope.documents, start=1):
            if _LOG.isEnabledFor(logging.DEBUG):
                _LOG.debug(
                    "Processing document %d/%d: id=%s source=%s nodes=%d",
                    index,
                    total,
                    document.id,
                    document.source,
                    len(document.nodes),
                )
            outputs.append(
                await self._run_document_async(document, ctx, checkpoint_hook=checkpoint_hook)
            )
        return outputs

    async def run_async_resumable(
        self,
        document: CanonicalDocument,
        ctx: LoopRunContext,
        *,
        start_stage: str,
        resume_units: list[LearningUnit] | None = None,
        resume_annotations: list[Annotation] | None = None,
        resume_concepts: ConceptMap | None = None,
        resume_graph: KnowledgeGraph | None = None,
        checkpoint_hook: (Callable[[str, dict[str, Any]], Awaitable[None] | None] | None) = None,
    ) -> LoopDocumentOutput:
        """Continue a single document's chain from an intermediate stage.

        Mirrors the orchestrator's resume semantics: ``page_grouping`` needs a
        normalized ``document``, ``graph_builder`` additionally needs
        ``resume_units``/``resume_concepts``, and ``sequence_builder`` needs a
        ``resume_graph`` too.
        """
        pages: list[PageContext] = []

        if start_stage == "page_grouping":
            pages = await self.run_stage_async("page_grouping", build_page_contexts, ctx, document)
        elif start_stage == "graph_builder":
            if resume_units is None or resume_concepts is None:
                raise ValueError(
                    "resume_units and resume_concepts are required when start_stage=graph_builder"
                )
            units = list(resume_units)
            concepts = resume_concepts
            annotations = list(resume_annotations or [])
        elif start_stage == "sequence_builder":
            if resume_units is None or resume_concepts is None or resume_graph is None:
                raise ValueError(
                    "resume_units, resume_concepts, and resume_graph are required when "
                    "start_stage=sequence_builder"
                )
            units = list(resume_units)
            concepts = resume_concepts
            annotations = list(resume_annotations or [])
        else:
            raise ValueError(f"Unsupported start_stage '{start_stage}'")

        if start_stage == "page_grouping":
            pages = await self.run_stage_async("enricher", self._enricher.enrich_pages, ctx, pages)
            units = await self.run_stage_async(
                "unit_builder", self._unit_builder.build_pages, ctx, pages
            )
            concepts = await self.run_stage_async(
                "concept_extractor",
                self._concept_extractor.extract_pages,
                ctx,
                pages,
                units,
            )
            annotations = [ann for p in pages for ann in p.annotations]
            await self._invoke_checkpoint_hook(
                checkpoint_hook,
                "concept_extractor",
                {
                    "document": document,
                    "units": units,
                    "annotations": annotations,
                    "concepts": concepts,
                },
            )

        if start_stage != "sequence_builder":
            graph = await self.run_stage_async(
                "graph_builder",
                self._graph_builder.build,
                ctx,
                units,
                concepts,
            )
            await self._invoke_checkpoint_hook(
                checkpoint_hook,
                "graph_builder",
                {
                    "document": document,
                    "units": units,
                    "annotations": annotations,
                    "concepts": concepts,
                    "graph": graph,
                },
            )
        else:
            graph = resume_graph
            assert graph is not None

        study_plan = await self.run_stage_async(
            "sequence_builder",
            self._sequence_builder.build,
            ctx,
            graph,
        )

        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "Document resume complete: start_stage=%s source=%s — %d pages, %d units, "
                "%d concepts, %d graph nodes, %d lessons",
                start_stage,
                document.source,
                len(pages),
                len(units),
                len(concepts.concepts),
                len(graph.nodes),
                study_plan.total_lessons,
            )
        return LoopDocumentOutput(
            document=document,
            pages=pages,
            units=units,
            concepts=concepts,
            graph=graph,
            study_plan=study_plan,
            annotations=annotations,
        )

    def run_stage(
        self,
        stage_name: str,
        fn: Callable[..., Any],
        ctx: LoopRunContext,
        *args: Any,
    ) -> Any:
        """Run a single stage with logging, events, and optional retry."""
        self._emit(
            EventType.STAGE_STARTED,
            stage_name,
            {"stage": stage_name},
            ctx.pipeline_id,
        )
        _LOG.info("Stage: %s — started", stage_name)
        input_stats = _stage_stats(stage_name, args[0] if args else None)
        if input_stats:
            _LOG.debug("Stage: %s — input stats: %s", stage_name, input_stats)
        stage_start = time.monotonic()

        if self._retry_policy is not None and self._retry_policy.max_retries > 0:
            retrier = with_retry(
                fn,
                policy=self._retry_policy,
                stage_name=stage_name,
                event_fn=self._event_bus.publish,
                pipeline_id=ctx.pipeline_id,
            )
            result: RetryResult = retrier(*args)
            ctx.retry_results[stage_name] = result

            if result.error is not None:
                self._emit(
                    EventType.STAGE_FAILED,
                    stage_name,
                    {
                        "error": str(result.error),
                        "attempts": result.attempts,
                        "elapsed_seconds": result.total_seconds,
                    },
                    ctx.pipeline_id,
                )
                raise result.error

            value = result.value
        else:
            value = fn(*args)

        elapsed = time.monotonic() - stage_start
        self._emit(
            EventType.STAGE_COMPLETED,
            stage_name,
            {"elapsed_seconds": elapsed},
            ctx.pipeline_id,
        )
        _LOG.info("Stage: %s — completed in %.3fs", stage_name, elapsed)
        _LOG.debug(
            "Stage: %s — output stats: %s",
            stage_name,
            _stage_stats(stage_name, value),
        )

        return value

    async def run_stage_async(
        self,
        stage_name: str,
        fn: Callable[..., Any],
        ctx: LoopRunContext,
        *args: Any,
    ) -> Any:
        """Run a single stage asynchronously with non-blocking retries."""
        self._emit(
            EventType.STAGE_STARTED,
            stage_name,
            {"stage": stage_name},
            ctx.pipeline_id,
        )
        _LOG.info("Stage: %s — started", stage_name)
        input_stats = _stage_stats(stage_name, args[0] if args else None)
        if input_stats:
            _LOG.debug("Stage: %s — input stats: %s", stage_name, input_stats)
        stage_start = time.monotonic()

        if self._retry_policy is not None and self._retry_policy.max_retries > 0:
            retrier = with_retry_async(
                fn,
                policy=self._retry_policy,
                stage_name=stage_name,
                event_fn=self._event_bus.publish,
                pipeline_id=ctx.pipeline_id,
            )
            result: RetryResult = await retrier(*args)
            ctx.retry_results[stage_name] = result

            if result.error is not None:
                self._emit(
                    EventType.STAGE_FAILED,
                    stage_name,
                    {
                        "error": str(result.error),
                        "attempts": result.attempts,
                        "elapsed_seconds": result.total_seconds,
                    },
                    ctx.pipeline_id,
                )
                raise result.error

            value = result.value
        else:
            value = await asyncio.to_thread(fn, *args)

        elapsed = time.monotonic() - stage_start
        self._emit(
            EventType.STAGE_COMPLETED,
            stage_name,
            {"elapsed_seconds": elapsed},
            ctx.pipeline_id,
        )
        _LOG.info("Stage: %s — completed in %.3fs", stage_name, elapsed)
        output_stats = _stage_stats(stage_name, value)
        if output_stats:
            _LOG.debug("Stage: %s — output stats: %s", stage_name, output_stats)

        return value

    # ── Per-document sub-flow ───────────────────────────────────────────────

    def _run_document(
        self,
        document: CanonicalDocument,
        ctx: LoopRunContext,
    ) -> LoopDocumentOutput:
        """Run the full chain synchronously for a single document."""
        document = self.run_stage("normalizer", self._normalizer.normalize, ctx, document)
        pages = self.run_stage("page_grouping", build_page_contexts, ctx, document)
        pages = self.run_stage("enricher", self._enricher.enrich_pages, ctx, pages)
        units = self.run_stage("unit_builder", self._unit_builder.build_pages, ctx, pages)
        concepts = self.run_stage(
            "concept_extractor",
            self._concept_extractor.extract_pages,
            ctx,
            pages,
            units,
        )
        graph = self.run_stage("graph_builder", self._graph_builder.build, ctx, units, concepts)
        study_plan = self.run_stage("sequence_builder", self._sequence_builder.build, ctx, graph)
        annotations = [ann for p in pages for ann in p.annotations]
        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "Document complete: source=%s — %d pages, %d units, %d concepts, "
                "%d graph nodes, %d lessons",
                document.source,
                len(pages),
                len(units),
                len(concepts.concepts),
                len(graph.nodes),
                study_plan.total_lessons,
            )
        return LoopDocumentOutput(
            document=document,
            pages=pages,
            units=units,
            concepts=concepts,
            graph=graph,
            study_plan=study_plan,
            annotations=annotations,
        )

    async def _run_document_async(
        self,
        document: CanonicalDocument,
        ctx: LoopRunContext,
        checkpoint_hook: (Callable[[str, dict[str, Any]], Awaitable[None] | None] | None) = None,
    ) -> LoopDocumentOutput:
        """Run the full chain asynchronously for a single document."""
        document = await self.run_stage_async(
            "normalizer", self._normalizer.normalize, ctx, document
        )
        await self._invoke_checkpoint_hook(
            checkpoint_hook,
            "normalizer",
            {"document": document},
        )

        pages = await self.run_stage_async("page_grouping", build_page_contexts, ctx, document)
        pages = await self.run_stage_async("enricher", self._enricher.enrich_pages, ctx, pages)
        units = await self.run_stage_async(
            "unit_builder", self._unit_builder.build_pages, ctx, pages
        )
        concepts = await self.run_stage_async(
            "concept_extractor",
            self._concept_extractor.extract_pages,
            ctx,
            pages,
            units,
        )
        annotations = [ann for p in pages for ann in p.annotations]
        await self._invoke_checkpoint_hook(
            checkpoint_hook,
            "concept_extractor",
            {
                "document": document,
                "units": units,
                "annotations": annotations,
                "concepts": concepts,
            },
        )

        graph = await self.run_stage_async(
            "graph_builder",
            self._graph_builder.build,
            ctx,
            units,
            concepts,
        )
        await self._invoke_checkpoint_hook(
            checkpoint_hook,
            "graph_builder",
            {
                "document": document,
                "units": units,
                "annotations": annotations,
                "concepts": concepts,
                "graph": graph,
            },
        )

        study_plan = await self.run_stage_async(
            "sequence_builder",
            self._sequence_builder.build,
            ctx,
            graph,
        )

        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "Document complete: source=%s — %d pages, %d units, %d concepts, "
                "%d graph nodes, %d lessons",
                document.source,
                len(pages),
                len(units),
                len(concepts.concepts),
                len(graph.nodes),
                study_plan.total_lessons,
            )
        return LoopDocumentOutput(
            document=document,
            pages=pages,
            units=units,
            concepts=concepts,
            graph=graph,
            study_plan=study_plan,
            annotations=annotations,
        )

    # ── Internal helpers ────────────────────────────────────────────────────

    @staticmethod
    async def _invoke_checkpoint_hook(
        checkpoint_hook: Callable[[str, dict[str, Any]], Awaitable[None] | None] | None,
        stage_name: str,
        payload: dict[str, Any],
    ) -> None:
        if checkpoint_hook is None:
            return
        maybe_awaitable = checkpoint_hook(stage_name, payload)
        if asyncio.iscoroutine(maybe_awaitable):
            await maybe_awaitable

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
