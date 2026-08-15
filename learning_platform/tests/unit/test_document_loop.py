"""Unit tests for the ``DocumentLoop`` and multi-document envelope handling.

Covers fanning the page-based sub-flow out over every ``CanonicalDocument``
in a ``DocumentEnvelope``: per-document outputs, primary selection, event
emission per document, and the async/resumable paths.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest

from learning_platform.models.annotation import DefinitionAnnotation
from learning_platform.models.concept import Concept, ConceptCategory, ConceptMap
from learning_platform.models.document import (
    CanonicalDocument,
    DocumentEnvelope,
    DocumentMetadata,
    DocumentNode,
    Heading,
    HeadingLevel,
    Paragraph,
    StyledText,
    TextRun,
)
from learning_platform.models.knowledge_graph import (
    GraphNode,
    KnowledgeGraph,
    NodeType,
)
from learning_platform.models.learning_unit import Difficulty, LearningUnit, UnitType
from learning_platform.models.sequence import Lesson, StudyPlan
from learning_platform.pipeline.document_loop import (
    DocumentLoop,
    LoopDocumentOutput,
    LoopRunContext,
)
from learning_platform.pipeline.event_bus import EventBus, SimpleEventBus
from learning_platform.pipeline.events import EventType, PipelineEvent
from learning_platform.pipeline.orchestrator import PipelineOrchestrator
from learning_platform.pipeline.plugins import PluginRegistry
from learning_platform.pipeline.retry import RetryPolicy

# ── Stub stages ─────────────────────────────────────────────────────────────


class StubNormalizer:
    """Pass-through normalizer that records its inputs."""

    def __init__(self) -> None:
        self.calls: list[CanonicalDocument] = []

    def normalize(self, document: CanonicalDocument) -> CanonicalDocument:
        self.calls.append(document)
        return document


class StubEnricher:
    """Attaches one annotation to every page."""

    def __init__(self) -> None:
        self.calls: int = 0

    def enrich_pages(self, pages: list[Any]) -> list[Any]:
        self.calls += 1
        for page in pages:
            page.annotations = [
                DefinitionAnnotation(
                    node_id=uuid4(),
                    term="algorithm",
                    definition_text="A procedure.",
                )
            ]
        return pages


class StubUnitBuilder:
    """Returns one unit per call."""

    def __init__(self) -> None:
        self.calls: int = 0

    def build_pages(self, pages: list[Any]) -> list[LearningUnit]:
        self.calls += 1
        return [
            LearningUnit(
                id=uuid4(),
                unit_type=UnitType.LESSON,
                title=f"Lesson {self.calls}",
                learning_objectives=["Understand X"],
                difficulty=Difficulty.BASIC,
                estimated_study_time_minutes=10,
            )
        ]


class StubConceptExtractor:
    """Returns a fixed concept map per call."""

    def __init__(self) -> None:
        self.calls: int = 0

    def extract_pages(self, pages: list[Any], units: list[LearningUnit]) -> ConceptMap:
        self.calls += 1
        return ConceptMap(
            concepts=[
                Concept(
                    id=uuid4(),
                    name=f"concept-{self.calls}",
                    category=ConceptCategory.CONCEPT,
                    importance=0.5,
                    mention_count=1,
                )
            ]
        )


class StubGraphBuilder:
    """Returns a graph with a node per call."""

    def __init__(self) -> None:
        self.calls: int = 0

    def build(self, units: list[LearningUnit], concepts: ConceptMap) -> KnowledgeGraph:
        self.calls += 1
        node_id = uuid4()
        return KnowledgeGraph(
            nodes=[
                GraphNode(
                    id=node_id,
                    label=f"node-{self.calls}",
                    node_type=NodeType.UNIT,
                )
            ],
            edges=[],
        )


class StubSequenceBuilder:
    """Returns a fixed study plan per call."""

    def __init__(self) -> None:
        self.calls: int = 0

    def build(self, graph: KnowledgeGraph) -> StudyPlan:
        self.calls += 1
        lesson = Lesson(
            unit_id=uuid4(),
            order=0,
            title=f"Plan {self.calls}",
            difficulty="basic",
            estimated_minutes=10,
        )
        return StudyPlan(
            title=f"Plan {self.calls}",
            lessons=[lesson],
            total_estimated_minutes=10,
            total_lessons=1,
        )


class StubEnvelopeParser:
    """Parser that returns an envelope with two documents."""

    def __init__(self) -> None:
        self.documents = [
            _make_document(source="primary.pdf"),
            _make_document(source="secondary.pdf"),
        ]

    def parse(self, source: str) -> DocumentEnvelope:
        return DocumentEnvelope(documents=self.documents)

    def supports(self, source: str) -> bool:
        return True

    def confidence(self, source: str) -> float:
        return 0.9


URL_PRIMARY = "https://example.com/book/"
URL_SECONDARY = "https://example.com/book/part2.html"


class StubUrlEnvelopeParser:
    """Parser returning an envelope with two URL-sourced documents.

    Mirrors the playwright parser's deterministic document ids: each
    document's ``id`` is derived from its own source via ``stable_doc_id``.
    """

    def __init__(self) -> None:
        from learning_platform.service import stable_doc_id

        self.documents = [
            _make_document(source=URL_PRIMARY, doc_id=UUID(stable_doc_id(URL_PRIMARY)[:32])),
            _make_document(source=URL_SECONDARY, doc_id=UUID(stable_doc_id(URL_SECONDARY)[:32])),
        ]

    def parse(self, source: str) -> DocumentEnvelope:
        return DocumentEnvelope(documents=self.documents)

    def supports(self, source: str) -> bool:
        return True

    def confidence(self, source: str) -> float:
        return 0.9


class StubBareParser:
    """Parser that still returns a bare document (envelope coercion path)."""

    def __init__(self) -> None:
        self.document = _make_document(source="bare.pdf")

    def parse(self, source: str) -> CanonicalDocument:
        return self.document

    def supports(self, source: str) -> bool:
        return True

    def confidence(self, source: str) -> float:
        return 0.9


class FailingNormalizer:
    """Normalizer that always raises."""

    def normalize(self, document: CanonicalDocument) -> CanonicalDocument:
        raise RuntimeError("normalize failed")


# ── Helpers ─────────────────────────────────────────────────────────────────


def _make_document(source: str, doc_id: UUID | None = None) -> CanonicalDocument:
    node = DocumentNode(
        content=Heading(
            level=HeadingLevel.SECTION,
            text=StyledText(runs=[TextRun(text="Section")]),
        ),
        page=1,
    )
    para = DocumentNode(
        content=Paragraph(text=StyledText(runs=[TextRun(text="Body text.")])),
        page=1,
    )
    return CanonicalDocument(
        id=doc_id or uuid4(),
        source=source,
        title=source,
        metadata=DocumentMetadata(title=source),
        nodes=[node, para],
    )


def _make_loop(
    *,
    normalizer: Any = None,
    enricher: Any = None,
    unit_builder: Any = None,
    concept_extractor: Any = None,
    graph_builder: Any = None,
    sequence_builder: Any = None,
    event_bus: EventBus | None = None,
    retry_policy: RetryPolicy | None = None,
) -> DocumentLoop:
    return DocumentLoop(
        normalizer=normalizer or StubNormalizer(),
        enricher=enricher or StubEnricher(),
        unit_builder=unit_builder or StubUnitBuilder(),
        concept_extractor=concept_extractor or StubConceptExtractor(),
        graph_builder=graph_builder or StubGraphBuilder(),
        sequence_builder=sequence_builder or StubSequenceBuilder(),
        event_bus=event_bus or SimpleEventBus(),
        plugin_registry=PluginRegistry(),
        retry_policy=retry_policy,
    )


def _make_orchestrator(
    parser: Any,
    *,
    retry_policy: RetryPolicy | None = None,
) -> PipelineOrchestrator:
    return PipelineOrchestrator(
        parser=parser,
        normalizer=StubNormalizer(),
        enricher=StubEnricher(),
        unit_builder=StubUnitBuilder(),
        concept_extractor=StubConceptExtractor(),
        graph_builder=StubGraphBuilder(),
        sequence_builder=StubSequenceBuilder(),
        event_bus=SimpleEventBus(),
        plugin_registry=PluginRegistry(),
        retry_policy=retry_policy,
    )


# ── DocumentLoop ────────────────────────────────────────────────────────────


class TestDocumentLoopRun:
    """Test ``DocumentLoop.run`` fans the chain out over the envelope."""

    def test_returns_one_output_per_document(self) -> None:
        normalizer = StubNormalizer()
        enricher = StubEnricher()
        unit_builder = StubUnitBuilder()
        concept_extractor = StubConceptExtractor()
        graph_builder = StubGraphBuilder()
        sequence_builder = StubSequenceBuilder()
        loop = _make_loop(
            normalizer=normalizer,
            enricher=enricher,
            unit_builder=unit_builder,
            concept_extractor=concept_extractor,
            graph_builder=graph_builder,
            sequence_builder=sequence_builder,
        )
        envelope = DocumentEnvelope(documents=[_make_document("a.pdf"), _make_document("b.pdf")])

        outputs = loop.run(envelope, LoopRunContext(pipeline_id=uuid4()))

        assert len(outputs) == 2
        assert isinstance(outputs[0], LoopDocumentOutput)
        assert len(normalizer.calls) == 2
        assert enricher.calls == 2
        assert unit_builder.calls == 2
        assert concept_extractor.calls == 2
        assert graph_builder.calls == 2
        assert sequence_builder.calls == 2

    def test_each_output_carries_document_specific_artifacts(self) -> None:
        loop = _make_loop()
        envelope = DocumentEnvelope(documents=[_make_document("a.pdf"), _make_document("b.pdf")])

        outputs = loop.run(envelope, LoopRunContext(pipeline_id=uuid4()))

        assert outputs[0].document.source == "a.pdf"
        assert outputs[1].document.source == "b.pdf"
        assert outputs[0].units[0].title != outputs[1].units[0].title
        assert len(outputs[0].annotations) >= 1
        assert len(outputs[1].annotations) >= 1

    def test_run_async_matches_run(self) -> None:
        import asyncio

        loop = _make_loop()
        envelope = DocumentEnvelope(documents=[_make_document("a.pdf"), _make_document("b.pdf")])

        async def _go() -> list[LoopDocumentOutput]:
            return await loop.run_async(envelope, LoopRunContext(pipeline_id=uuid4()))

        outputs = asyncio.run(_go())

        assert len(outputs) == 2
        assert outputs[0].document.source == "a.pdf"
        assert outputs[1].document.source == "b.pdf"


class TestDocumentLoopEvents:
    """Test stage events are emitted per document."""

    def test_stage_events_emitted_for_each_document(self) -> None:
        collected: list[PipelineEvent] = []
        bus = SimpleEventBus()
        bus.subscribe(collected.append)
        loop = _make_loop(event_bus=bus)
        envelope = DocumentEnvelope(documents=[_make_document("a.pdf"), _make_document("b.pdf")])

        loop.run(envelope, LoopRunContext(pipeline_id=uuid4()))

        normalizer_started = [
            e
            for e in collected
            if e.event_type == EventType.STAGE_STARTED and e.stage == "normalizer"
        ]
        normalizer_completed = [
            e
            for e in collected
            if e.event_type == EventType.STAGE_COMPLETED and e.stage == "normalizer"
        ]
        assert len(normalizer_started) == 2
        assert len(normalizer_completed) == 2

    def test_stage_failure_emits_stage_failed_event(self) -> None:
        collected: list[PipelineEvent] = []
        bus = SimpleEventBus()
        bus.subscribe(collected.append)
        loop = _make_loop(
            normalizer=FailingNormalizer(),
            event_bus=bus,
            retry_policy=RetryPolicy(max_retries=1, base_delay=0.001),
        )
        envelope = DocumentEnvelope(documents=[_make_document("a.pdf")])

        with pytest.raises(RuntimeError, match="normalize failed"):
            loop.run(envelope, LoopRunContext(pipeline_id=uuid4()))

        assert any(
            e.event_type == EventType.STAGE_FAILED and e.stage == "normalizer" for e in collected
        )

    def test_run_stage_records_retry_results(self) -> None:
        loop = _make_loop(retry_policy=RetryPolicy(max_retries=0))
        ctx = LoopRunContext(pipeline_id=uuid4())
        value = loop.run_stage("normalizer", _identity, ctx, 42)

        assert value == 42
        assert ctx.retry_results == {}


def _identity(value: Any) -> Any:
    return value


# ── Orchestrator envelope handling ──────────────────────────────────────────


class TestOrchestratorEnvelope:
    """Test orchestrator + envelope parser integration."""

    def test_documents_list_has_one_entry_per_sub_document(self) -> None:
        orch = _make_orchestrator(StubEnvelopeParser())

        result = orch.run("primary.pdf")

        assert len(result.documents) == 2

    def test_aggregate_fields_match_primary(self) -> None:
        orch = _make_orchestrator(StubEnvelopeParser())

        result = orch.run("primary.pdf")

        assert result.document.source == "primary.pdf"
        assert result.documents[0].document is result.document
        assert result.units == result.documents[0].units
        assert result.concepts is result.documents[0].concepts
        assert result.graph is result.documents[0].graph
        assert result.study_plan is result.documents[0].study_plan
        assert result.annotations == result.documents[0].annotations

    def test_primary_matches_requested_source(self) -> None:
        orch = _make_orchestrator(StubEnvelopeParser())

        result = orch.run("secondary.pdf")

        assert result.document.source == "secondary.pdf"

    def test_bare_document_parser_is_coerced(self) -> None:
        orch = _make_orchestrator(StubBareParser())

        result = orch.run("bare.pdf")

        assert len(result.documents) == 1
        assert result.documents[0].document is result.document

    def test_run_async_populates_documents(self) -> None:
        import asyncio

        orch = _make_orchestrator(StubEnvelopeParser())

        async def _go() -> Any:
            return await orch.run_async("primary.pdf")

        result = asyncio.run(_go())

        assert len(result.documents) == 2
        assert result.document.source == "primary.pdf"

    def test_run_async_resumable_supports_single_document(self) -> None:
        import asyncio

        orch = _make_orchestrator(StubEnvelopeParser())
        unit = LearningUnit(
            id=uuid4(),
            unit_type=UnitType.LESSON,
            title="Resumed",
            learning_objectives=[],
            difficulty=Difficulty.BASIC,
            estimated_study_time_minutes=5,
        )
        concepts = ConceptMap(concepts=[])

        async def _go() -> Any:
            return await orch.run_async_resumable(
                "primary.pdf",
                start_stage="graph_builder",
                resume_document=_make_document("primary.pdf"),
                resume_units=[unit],
                resume_annotations=[],
                resume_concepts=concepts,
            )

        result = asyncio.run(_go())

        assert result.document.source == "primary.pdf"
        assert result.units == [unit]
        assert result.graph is not None


class TestOrchestratorEnvelopeValidation:
    """Test resume-path validation still applies."""

    def test_resume_graph_builder_requires_units(self) -> None:
        import asyncio

        orch = _make_orchestrator(StubEnvelopeParser())

        async def _go() -> Any:
            return await orch.run_async_resumable(
                "primary.pdf",
                start_stage="graph_builder",
                resume_document=_make_document("primary.pdf"),
                resume_concepts=ConceptMap(concepts=[]),
            )

        with pytest.raises(ValueError, match="resume_units"):
            asyncio.run(_go())

    def test_resume_sequence_builder_requires_graph(self) -> None:
        import asyncio

        orch = _make_orchestrator(StubEnvelopeParser())

        async def _go() -> Any:
            return await orch.run_async_resumable(
                "primary.pdf",
                start_stage="sequence_builder",
                resume_document=_make_document("primary.pdf"),
                resume_units=[],
                resume_concepts=ConceptMap(concepts=[]),
            )

        with pytest.raises(ValueError, match="resume_graph"):
            asyncio.run(_go())


class TestServiceMultiDocumentPersistence:
    """Test ``LearningPlatformService.process`` persists every sub-document."""

    @pytest.fixture
    async def engine(self) -> Any:
        from sqlalchemy.ext.asyncio import create_async_engine

        import learning_platform.infrastructure.persistence.models  # noqa: F401
        from learning_platform.infrastructure.persistence.models.base import Base

        eng = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield eng
        await eng.dispose()

    @pytest.fixture
    async def session(self, engine: Any) -> Any:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as sess:
            yield sess

    async def test_process_persists_every_sub_document(self, session: Any) -> None:
        from sqlalchemy import select

        from learning_platform.infrastructure.persistence.models.annotation import (
            AnnotationRow,
        )
        from learning_platform.infrastructure.persistence.models.document import (
            CanonicalDocumentRow,
        )
        from learning_platform.infrastructure.persistence.models.learning_unit import (
            LearningUnitRow,
        )
        from learning_platform.service import LearningPlatformService, stable_doc_id

        orch = _make_orchestrator(StubEnvelopeParser())

        result = await LearningPlatformService().process(
            "primary.pdf",
            session=session,
            orchestrator=orch,
            owner_sub="user-1",
        )

        assert len(result.documents) == 2

        rows = (await session.execute(select(CanonicalDocumentRow))).scalars().all()
        assert {r.source for r in rows} == {"primary.pdf", "secondary.pdf"}

        primary_id = UUID(stable_doc_id("primary.pdf")[:32])
        primary_row = await session.get(CanonicalDocumentRow, primary_id)
        assert primary_row is not None
        assert primary_row.owner_sub == "user-1"

        annotation_doc_ids = (
            (await session.execute(select(AnnotationRow.document_id).distinct())).scalars().all()
        )
        unit_doc_ids = (
            (await session.execute(select(LearningUnitRow.document_id).distinct())).scalars().all()
        )
        assert len(annotation_doc_ids) == 2
        assert len(unit_doc_ids) == 2

    async def test_reprocess_updates_artifacts_for_all_documents(self, session: Any) -> None:
        from sqlalchemy import func, select

        from learning_platform.infrastructure.persistence.models.document import (
            CanonicalDocumentRow,
        )
        from learning_platform.infrastructure.persistence.models.learning_unit import (
            LearningUnitRow,
        )
        from learning_platform.service import LearningPlatformService

        orch = _make_orchestrator(StubEnvelopeParser())
        svc = LearningPlatformService()

        await svc.process("primary.pdf", session=session, orchestrator=orch)
        await svc.process("primary.pdf", session=session, orchestrator=orch)

        doc_count = await session.scalar(select(func.count()).select_from(CanonicalDocumentRow))
        unit_count = await session.scalar(select(func.count()).select_from(LearningUnitRow))

        assert doc_count == 2
        assert unit_count == 2

    async def test_process_persists_every_sub_document_for_url_source(self, session: Any) -> None:
        from sqlalchemy import select

        from learning_platform.infrastructure.persistence.models.annotation import (
            AnnotationRow,
        )
        from learning_platform.infrastructure.persistence.models.document import (
            CanonicalDocumentRow,
        )
        from learning_platform.infrastructure.persistence.models.learning_unit import (
            LearningUnitRow,
        )
        from learning_platform.service import LearningPlatformService, stable_doc_id

        orch = _make_orchestrator(StubUrlEnvelopeParser())

        result = await LearningPlatformService().process(
            URL_PRIMARY,
            session=session,
            orchestrator=orch,
            owner_sub="user-1",
        )

        assert len(result.documents) == 2

        rows = (await session.execute(select(CanonicalDocumentRow))).scalars().all()
        assert {r.source for r in rows} == {URL_PRIMARY, URL_SECONDARY}

        primary_id = UUID(stable_doc_id(URL_PRIMARY)[:32])
        secondary_id = UUID(stable_doc_id(URL_SECONDARY)[:32])
        assert {r.id for r in rows} == {primary_id, secondary_id}

        for out in result.documents:
            assert out.document.id == UUID(stable_doc_id(out.document.source)[:32])

        by_id = {r.id: r for r in rows}
        assert by_id[primary_id].source == URL_PRIMARY
        assert by_id[primary_id].owner_sub == "user-1"

        annotation_doc_ids = set(
            (await session.execute(select(AnnotationRow.document_id).distinct())).scalars().all()
        )
        unit_doc_ids = set(
            (await session.execute(select(LearningUnitRow.document_id).distinct())).scalars().all()
        )
        assert annotation_doc_ids == {primary_id, secondary_id}
        assert unit_doc_ids == {primary_id, secondary_id}

    async def test_reprocess_updates_artifacts_for_all_documents_url_source(
        self, session: Any
    ) -> None:
        from sqlalchemy import func, select

        from learning_platform.infrastructure.persistence.models.document import (
            CanonicalDocumentRow,
        )
        from learning_platform.infrastructure.persistence.models.learning_unit import (
            LearningUnitRow,
        )
        from learning_platform.service import LearningPlatformService

        orch = _make_orchestrator(StubUrlEnvelopeParser())
        svc = LearningPlatformService()

        await svc.process(URL_PRIMARY, session=session, orchestrator=orch)
        await svc.process(URL_PRIMARY, session=session, orchestrator=orch)

        doc_count = await session.scalar(select(func.count()).select_from(CanonicalDocumentRow))
        unit_count = await session.scalar(select(func.count()).select_from(LearningUnitRow))

        assert doc_count == 2
        assert unit_count == 2
