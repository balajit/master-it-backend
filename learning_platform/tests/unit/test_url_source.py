"""Unit tests for URL-source routing in the pipeline orchestrator.

Covers ``UrlToPdfSource`` resolution: http(s) sources are scraped to a local
PDF before the parser stage, while file paths pass through untouched.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from learning_platform.models.annotation import Annotation, DefinitionAnnotation
from learning_platform.models.concept import Concept, ConceptCategory, ConceptMap
from learning_platform.models.document import (
    CanonicalDocument,
    DocumentMetadata,
    DocumentNode,
    NodeType,
    Paragraph,
    StyledText,
    TextRun,
)
from learning_platform.models.knowledge_graph import (
    EdgeType,
    GraphEdge,
    GraphNode,
    KnowledgeGraph,
)
from learning_platform.models.knowledge_graph import NodeType as GraphNodeType
from learning_platform.models.learning_unit import Difficulty, LearningUnit, UnitType
from learning_platform.models.sequence import Checkpoint, Lesson, Milestone, StudyPlan
from learning_platform.pipeline.event_bus import SimpleEventBus
from learning_platform.pipeline.orchestrator import PipelineOrchestrator
from learning_platform.pipeline.plugins import PluginRegistry


def _text(text: str) -> StyledText:
    return StyledText(runs=[TextRun(text=text)])


def _make_document() -> CanonicalDocument:
    node = DocumentNode(
        id=uuid4(),
        node_type=NodeType.PARAGRAPH,
        content=Paragraph(text=_text("Introduction paragraph.")),
        page=1,
    )
    return CanonicalDocument(
        source="test.pdf",
        title="Test",
        metadata=DocumentMetadata(title="Test"),
        nodes=[node],
    )


def _make_annotations() -> list[Annotation]:
    return [
        DefinitionAnnotation(
            node_id=uuid4(),
            term="algorithm",
            definition_text="A step-by-step procedure.",
        )
    ]


def _make_units() -> list[LearningUnit]:
    return [
        LearningUnit(
            id=uuid4(),
            unit_type=UnitType.LESSON,
            title="Introduction",
            description="First lesson.",
            learning_objectives=["Understand X"],
            difficulty=Difficulty.BASIC,
            estimated_study_time_minutes=10,
        )
    ]


def _make_concepts() -> ConceptMap:
    return ConceptMap(
        concepts=[
            Concept(
                id=uuid4(),
                name="algorithm",
                category=ConceptCategory.CONCEPT,
                importance=0.8,
                mention_count=5,
            )
        ]
    )


def _make_graph() -> KnowledgeGraph:
    unit_id = uuid4()
    return KnowledgeGraph(
        nodes=[
            GraphNode(id=unit_id, node_type=GraphNodeType.UNIT, label="Introduction"),
        ],
        edges=[],
    )


def _make_study_plan() -> StudyPlan:
    milestone = Milestone(title="Finish", checkpoint="checkpoint")
    lesson = Lesson(unit_id=uuid4(), title="Lesson", milestone_id=milestone.id)
    checkpoint = Checkpoint(milestone_id=milestone.id, milestones=[milestone])
    return StudyPlan(plan=checkpoint)


# ── Stubs ────────────────────────────────────────────────────────────────────


class RecordingParser:
    """Parser that records the sources handed to ``parse``."""

    def __init__(self, document: CanonicalDocument | None = None) -> None:
        self._document = document or _make_document()
        self.sources: list[str] = []

    def parse(self, source: str) -> CanonicalDocument:
        self.sources.append(source)
        return self._document


class StubNormalizer:
    def normalize(self, document: CanonicalDocument) -> CanonicalDocument:
        return document


class StubEnricher:
    def __init__(self, annotations: list[Annotation] | None = None) -> None:
        self._annotations = annotations or _make_annotations()

    def enrich_pages(self, pages: list[Any]) -> list[Any]:
        for page in pages:
            page.annotations = list(self._annotations)
        return pages


class StubUnitBuilder:
    def __init__(self, units: list[LearningUnit] | None = None) -> None:
        self._units = units or _make_units()

    def build_pages(self, pages: list[Any]) -> list[LearningUnit]:
        return self._units


class StubConceptExtractor:
    def __init__(self, concepts: ConceptMap | None = None) -> None:
        self._concepts = concepts or _make_concepts()

    def extract_pages(
        self,
        pages: list[Any],
        units: list[LearningUnit],
    ) -> ConceptMap:
        return self._concepts


class StubGraphBuilder:
    def __init__(self, graph: KnowledgeGraph | None = None) -> None:
        self._graph = graph or _make_graph()

    def build(self, units: list[LearningUnit], concepts: ConceptMap) -> KnowledgeGraph:
        return self._graph


class StubSequenceBuilder:
    def __init__(self, plan: StudyPlan | None = None) -> None:
        self._plan = plan or _make_study_plan()

    def build(self, graph: KnowledgeGraph) -> StudyPlan:
        return self._plan


class RecordingUrlSource:
    """Records URLs passed to ``scrape_to_pdf`` and returns a canned path."""

    def __init__(self, pdf_path: str = "/tmp/generated.pdf") -> None:
        self._pdf_path = pdf_path
        self.urls: list[str] = []

    def scrape_to_pdf(self, url: str) -> str:
        self.urls.append(url)
        return self._pdf_path


# ── Helpers ──────────────────────────────────────────────────────────────────


def _build_orchestrator(**kwargs: Any) -> PipelineOrchestrator:
    return PipelineOrchestrator(
        parser=kwargs.get("parser", RecordingParser()),
        normalizer=kwargs.get("normalizer", StubNormalizer()),
        enricher=kwargs.get("enricher", StubEnricher()),
        unit_builder=kwargs.get("unit_builder", StubUnitBuilder()),
        concept_extractor=kwargs.get("concept_extractor", StubConceptExtractor()),
        graph_builder=kwargs.get("graph_builder", StubGraphBuilder()),
        sequence_builder=kwargs.get("sequence_builder", StubSequenceBuilder()),
        event_bus=kwargs.get("event_bus", SimpleEventBus()),
        plugin_registry=kwargs.get("plugin_registry", PluginRegistry()),
        url_source=kwargs.get("url_source"),
    )


# ── URL detection ────────────────────────────────────────────────────────────


def test_is_http_url_recognizes_http_and_https() -> None:
    orch = _build_orchestrator()
    assert orch._is_http_url("https://docs.example.com/guide")
    assert orch._is_http_url("http://docs.example.com/guide")
    assert not orch._is_http_url("/tmp/local.pdf")
    assert not orch._is_http_url("relative/path.pdf")
    assert not orch._is_http_url("ftp://example.com/file")
    assert not orch._is_http_url("https://")


# ── Source resolution ────────────────────────────────────────────────────────


def test_resolve_source_passes_file_paths_through_without_scraper() -> None:
    url_source = RecordingUrlSource()
    orch = _build_orchestrator(url_source=url_source)
    assert orch._resolve_source("/tmp/input.pdf") == "/tmp/input.pdf"
    assert url_source.urls == []


def test_resolve_source_scrapes_http_url_when_scraper_configured() -> None:
    url_source = RecordingUrlSource(pdf_path="/tmp/scraped.pdf")
    orch = _build_orchestrator(url_source=url_source)
    resolved = orch._resolve_source("https://docs.example.com/guide")
    assert resolved == "/tmp/scraped.pdf"
    assert url_source.urls == ["https://docs.example.com/guide"]


def test_resolve_source_returns_url_unchanged_without_scraper() -> None:
    orch = _build_orchestrator(url_source=None)
    assert orch._resolve_source("https://docs.example.com/guide") == (
        "https://docs.example.com/guide"
    )


# ── Sync pipeline ────────────────────────────────────────────────────────────


def test_run_with_url_source_scrapes_then_parses_pdf() -> None:
    parser = RecordingParser()
    url_source = RecordingUrlSource(pdf_path="/tmp/scraped.pdf")
    orch = _build_orchestrator(parser=parser, url_source=url_source)

    result = orch.run("https://docs.example.com/guide")

    assert url_source.urls == ["https://docs.example.com/guide"]
    assert parser.sources == ["/tmp/scraped.pdf"]
    assert result.document is not None
    assert result.study_plan is not None


def test_run_with_file_source_skips_scraper() -> None:
    parser = RecordingParser()
    url_source = RecordingUrlSource()
    orch = _build_orchestrator(parser=parser, url_source=url_source)

    orch.run("/tmp/input.pdf")

    assert url_source.urls == []
    assert parser.sources == ["/tmp/input.pdf"]


# ── Async pipeline ───────────────────────────────────────────────────────────


async def test_run_async_with_url_source_scrapes_then_parses_pdf() -> None:
    parser = RecordingParser()
    url_source = RecordingUrlSource(pdf_path="/tmp/scraped.pdf")
    orch = _build_orchestrator(parser=parser, url_source=url_source)

    result = await orch.run_async("https://docs.example.com/guide")

    assert url_source.urls == ["https://docs.example.com/guide"]
    assert parser.sources == ["/tmp/scraped.pdf"]
    assert result.study_plan is not None


async def test_run_async_with_file_source_skips_scraper() -> None:
    parser = RecordingParser()
    url_source = RecordingUrlSource()
    orch = _build_orchestrator(parser=parser, url_source=url_source)

    await orch.run_async("/tmp/input.pdf")

    assert url_source.urls == []
    assert parser.sources == ["/tmp/input.pdf"]


# ── Protocol conformance ─────────────────────────────────────────────────────


def test_recording_url_source_is_runtime_url_to_pdf_source() -> None:
    from learning_platform.pipeline.base import UrlToPdfSource

    assert isinstance(RecordingUrlSource(), UrlToPdfSource)
    assert not isinstance("/tmp/input.pdf", UrlToPdfSource)
