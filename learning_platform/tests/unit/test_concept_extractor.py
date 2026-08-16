"""Unit tests for ConceptExtractor and extraction strategies."""

from __future__ import annotations

from uuid import uuid4

import pytest

from learning_platform.models.annotation import (
    DefinitionAnnotation,
    EquationAssociationAnnotation,
    KeyTermAnnotation,
    ObjectiveAnnotation,
)
from learning_platform.models.concept import Concept, ConceptCategory, ConceptMap, RelationType
from learning_platform.models.document import (
    CanonicalDocument,
    Definition,
    DocumentMetadata,
    DocumentNode,
    Equation,
    Heading,
    HeadingLevel,
    Paragraph,
    StyledText,
    TextRun,
)
from learning_platform.models.learning_unit import LearningUnit, UnitType
from learning_platform.stages.concept_extractor.annotation_strategy import AnnotationStrategy
from learning_platform.stages.concept_extractor.extractor import ConceptExtractor
from learning_platform.stages.concept_extractor.llm_strategy import LlmConceptStrategy
from learning_platform.stages.concept_extractor.text_strategy import RuleBasedConceptExtractor

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────


def _doc(*nodes: DocumentNode) -> CanonicalDocument:
    return CanonicalDocument(
        source="test.pdf",
        title="Test",
        metadata=DocumentMetadata(title="Test"),
        nodes=list(nodes),
    )


def _para(text: str) -> DocumentNode:
    return DocumentNode(
        content=Paragraph(text=StyledText(runs=[TextRun(text=text)])),
    )


def _heading(text: str, level: int = 2) -> DocumentNode:
    return DocumentNode(
        content=Heading(
            level=HeadingLevel(min(level, 4)),
            text=StyledText(runs=[TextRun(text=text)]),
        ),
    )


def _equation_node(label: str) -> DocumentNode:
    return DocumentNode(content=Equation(label=label, latex="F = ma"))


def _definition_node(term: str, definition: str = "") -> DocumentNode:
    return DocumentNode(content=Definition(term=term, definition=definition))


def _unit(
    title: str,
    unit_type: UnitType = UnitType.LESSON,
    node_ids: list | None = None,
) -> LearningUnit:
    return LearningUnit(
        unit_type=unit_type,
        title=title,
        source_node_ids=node_ids or [],
    )


# ──────────────────────────────────────────────────────────────────────────────
# Concept model
# ──────────────────────────────────────────────────────────────────────────────


class TestConceptModel:
    def test_concept_by_name(self) -> None:
        c = Concept(name="gravity", category=ConceptCategory.CONCEPT)
        cmap = ConceptMap(concepts=[c])
        assert cmap.concept_by_name("gravity") is c
        assert cmap.concept_by_name("Gravity") is c
        assert cmap.concept_by_name("missing") is None

    def test_concepts_in_category(self) -> None:
        c1 = Concept(name="A", category=ConceptCategory.SKILL)
        c2 = Concept(name="B", category=ConceptCategory.FACT)
        c3 = Concept(name="C", category=ConceptCategory.SKILL)
        cmap = ConceptMap(concepts=[c1, c2, c3])
        skills = cmap.concepts_in_category(ConceptCategory.SKILL)
        assert len(skills) == 2


# ──────────────────────────────────────────────────────────────────────────────
# AnnotationStrategy
# ──────────────────────────────────────────────────────────────────────────────


class TestAnnotationStrategy:
    def test_definition_becomes_concept(self) -> None:
        ann = DefinitionAnnotation(
            node_id=uuid4(), term="photosynthesis", definition_text="converting light"
        )
        doc = _doc(_para("Photosynthesis is important."))
        concepts = AnnotationStrategy().extract(doc, [ann], [])
        assert len(concepts) == 1
        assert concepts[0].name == "photosynthesis"
        assert concepts[0].category == ConceptCategory.DEFINITION

    def test_key_term_becomes_concept(self) -> None:
        ann = KeyTermAnnotation(node_id=uuid4(), term="algorithm")
        doc = _doc(_para("An algorithm is a procedure."))
        concepts = AnnotationStrategy().extract(doc, [ann], [])
        assert len(concepts) == 1
        assert concepts[0].category == ConceptCategory.VOCABULARY

    def test_objective_becomes_skill(self) -> None:
        ann = ObjectiveAnnotation(node_id=uuid4(), objective_text="Understand Newton's laws")
        doc = _doc(_para("Some text."))
        concepts = AnnotationStrategy().extract(doc, [ann], [])
        assert len(concepts) == 1
        assert concepts[0].category == ConceptCategory.SKILL
        assert "Newton" in concepts[0].name

    def test_empty_annotations(self) -> None:
        doc = _doc(_para("Nothing special."))
        concepts = AnnotationStrategy().extract(doc, [], [])
        assert concepts == []


# ──────────────────────────────────────────────────────────────────────────────
# RuleBasedConceptExtractor (text_strategy)
# ──────────────────────────────────────────────────────────────────────────────


class TestRuleBasedConceptExtractor:
    def test_equation_node_becomes_formula(self) -> None:
        doc = _doc(_para("Background text."), _equation_node("eq. 3.2"))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        formulas = [c for c in cmap.concepts if c.category == ConceptCategory.FORMULA]
        assert len(formulas) == 1
        assert formulas[0].name == "eq. 3.2"

    def test_definition_node_becomes_definition(self) -> None:
        doc = _doc(_definition_node("gravity", "a force between masses"))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        definitions = [c for c in cmap.concepts if c.category == ConceptCategory.DEFINITION]
        assert len(definitions) == 1
        assert definitions[0].name == "gravity"

    def test_definition_annotation_becomes_concept(self) -> None:
        ann = DefinitionAnnotation(node_id=uuid4(), term="photosynthesis", definition_text="x")
        doc = _doc(_para("Some text."))
        cmap = RuleBasedConceptExtractor().extract(doc, [ann], [])
        definitions = [c for c in cmap.concepts if c.category == ConceptCategory.DEFINITION]
        assert len(definitions) == 1
        assert definitions[0].name == "photosynthesis"

    def test_key_term_annotation_becomes_vocabulary(self) -> None:
        ann = KeyTermAnnotation(node_id=uuid4(), term="algorithm")
        doc = _doc(_para("Some text."))
        cmap = RuleBasedConceptExtractor().extract(doc, [ann], [])
        vocab = [c for c in cmap.concepts if c.category == ConceptCategory.VOCABULARY]
        assert len(vocab) == 1
        assert vocab[0].name == "algorithm"

    def test_objective_annotation_becomes_skill(self) -> None:
        ann = ObjectiveAnnotation(node_id=uuid4(), objective_text="Understand Newton's laws")
        doc = _doc(_para("Some text."))
        cmap = RuleBasedConceptExtractor().extract(doc, [ann], [])
        skills = [c for c in cmap.concepts if c.category == ConceptCategory.SKILL]
        assert len(skills) == 1
        assert "Newton" in skills[0].name

    def test_equation_annotation_becomes_formula(self) -> None:
        ann = EquationAssociationAnnotation(node_id=uuid4(), label="eq. 4.1")
        doc = _doc(_para("Some text."))
        cmap = RuleBasedConceptExtractor().extract(doc, [ann], [])
        formulas = [c for c in cmap.concepts if c.category == ConceptCategory.FORMULA]
        assert len(formulas) == 1
        assert formulas[0].name == "eq. 4.1"

    def test_rule_detected(self) -> None:
        doc = _doc(_para("Rule: Always check your work."))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        rules = [c for c in cmap.concepts if c.category == ConceptCategory.RULE]
        assert len(rules) >= 1
        assert "check your work" in rules[0].name.lower()

    def test_law_detected(self) -> None:
        doc = _doc(_para("Law: Energy is conserved."))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        rules = [c for c in cmap.concepts if c.category == ConceptCategory.RULE]
        assert len(rules) >= 1

    def test_process_detected(self) -> None:
        doc = _doc(_para("Step 1: Heat the oven to 350 degrees."))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        processes = [c for c in cmap.concepts if c.category == ConceptCategory.PROCESS]
        assert len(processes) >= 1

    def test_algorithm_detected(self) -> None:
        doc = _doc(_para("Algorithm: Merge sort the array."))
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        processes = [c for c in cmap.concepts if c.category == ConceptCategory.PROCESS]
        assert len(processes) >= 1

    def test_empty_document(self) -> None:
        doc = _doc()
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        assert cmap.concepts == []
        assert cmap.relationships == []

    def test_mention_count_increases(self) -> None:
        doc = _doc(
            _definition_node("gravity", "a force between masses"),
            _para("The force of gravity is real."),
            _para("Gravity pulls objects down."),
        )
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        gravity = [c for c in cmap.concepts if c.name.lower() == "gravity"]
        assert len(gravity) == 1
        assert gravity[0].mention_count >= 2

    def test_importance_normalized(self) -> None:
        doc = _doc(
            _definition_node("gravity", "a force between masses"),
            _para("The force of gravity is real."),
            _para("Gravity pulls objects down."),
            _para("Step 1: Heat the oven."),
        )
        cmap = RuleBasedConceptExtractor().extract(doc, [], [])
        assert len(cmap.concepts) >= 2
        assert all(0.0 <= c.importance <= 1.0 for c in cmap.concepts)
        assert max(c.importance for c in cmap.concepts) == 1.0

    def test_co_occurrence_relationship(self) -> None:
        nid1 = uuid4()
        anns = [
            DefinitionAnnotation(node_id=nid1, term="force", definition_text="a push"),
            KeyTermAnnotation(node_id=nid1, term="motion"),
        ]
        doc = _doc(_para("force and motion"))
        cmap = RuleBasedConceptExtractor().extract(doc, anns, [])
        assert len(cmap.relationships) >= 1


# ──────────────────────────────────────────────────────────────────────────────
# LlmConceptStrategy (stub)
# ──────────────────────────────────────────────────────────────────────────────


class TestLlmConceptStrategy:
    def test_returns_empty(self) -> None:
        doc = _doc(_para("Some text."))
        concepts = LlmConceptStrategy().extract(doc, [], [])
        assert concepts == []


# ──────────────────────────────────────────────────────────────────────────────
# ConceptExtractor orchestrator
# ──────────────────────────────────────────────────────────────────────────────


class TestConceptExtractor:
    def test_empty_strategies(self) -> None:
        doc = _doc(_para("Text."))
        cmap = ConceptExtractor().extract(doc, [], [])
        assert cmap.concepts == []
        assert cmap.relationships == []

    def test_deduplication(self) -> None:
        doc = _doc(_para("Definition: gravity is a force."))

        ann = DefinitionAnnotation(node_id=uuid4(), term="gravity", definition_text="a force")
        strategies = [AnnotationStrategy()]
        cmap = ConceptExtractor(strategies).extract(doc, [ann], [])
        gravity = [c for c in cmap.concepts if c.name.lower() == "gravity"]
        assert len(gravity) == 1

    def test_importance_scored(self) -> None:
        doc = _doc(
            _para("Key term: algorithm appears often."),
            _para("The algorithm is used here."),
            _para("Another algorithm reference."),
        )
        anns = [
            KeyTermAnnotation(node_id=doc.nodes[0].id, term="algorithm"),
        ]
        cmap = ConceptExtractor([AnnotationStrategy()]).extract(doc, anns, [])
        assert len(cmap.concepts) >= 1
        assert cmap.concepts[0].importance > 0

    def test_relationships_detected(self) -> None:
        nid1 = uuid4()
        nid2 = uuid4()
        c1 = Concept(
            name="force",
            category=ConceptCategory.DEFINITION,
            source_node_ids=[nid1, nid2],
        )
        c2 = Concept(
            name="acceleration",
            category=ConceptCategory.CONCEPT,
            source_node_ids=[nid1, nid2],
        )
        extractor = ConceptExtractor()

        merged = extractor._deduplicate([c1, c2])
        rels = extractor._detect_relationships(merged, _doc())
        relate_to = [r for r in rels if r.relation_type == RelationType.RELATES_TO]
        assert len(relate_to) >= 1

    def test_unit_mapping(self) -> None:
        nid = uuid4()
        c = Concept(
            name="gravity",
            category=ConceptCategory.CONCEPT,
            source_node_ids=[nid],
        )
        u = _unit("Physics", node_ids=[nid])
        extractor = ConceptExtractor()
        merged = extractor._deduplicate([c])
        extractor._map_to_units(merged, [u])
        assert u.id in merged[0].source_unit_ids

    def test_multiple_strategies_composed(self) -> None:
        doc = _doc(
            _para("Definition: entropy is disorder."),
            _para("Learning objective: Calculate entropy."),
        )
        ann = DefinitionAnnotation(
            node_id=doc.nodes[0].id, term="entropy", definition_text="disorder"
        )

        class ObjectiveStrategy:
            def extract(self, document, annotations, units):
                return [Concept(name="Calculate entropy", category=ConceptCategory.SKILL)]

        strategies = [AnnotationStrategy(), ObjectiveStrategy()]
        cmap = ConceptExtractor(strategies).extract(doc, [ann], [])
        categories = {c.category for c in cmap.concepts}
        assert ConceptCategory.DEFINITION in categories
        assert ConceptCategory.SKILL in categories

    def test_concept_map_has_relationships(self) -> None:
        doc = _doc(
            _para("Definition: force causes motion."),
            _para("Key term: motion."),
        )
        anns = [
            DefinitionAnnotation(
                node_id=doc.nodes[0].id, term="force", definition_text="causes motion"
            ),
            KeyTermAnnotation(node_id=doc.nodes[1].id, term="motion"),
        ]
        cmap = ConceptExtractor([AnnotationStrategy()]).extract(doc, anns, [])
        # Both concepts share no nodes, so no relationship
        # But they exist as separate concepts
        assert len(cmap.concepts) == 2


# ──────────────────────────────────────────────────────────────────────────────
# Edge cases
# ──────────────────────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_strategy_failure_handled(self) -> None:
        class FailingStrategy:
            def extract(self, document, annotations, units):
                raise RuntimeError("boom")

        doc = _doc(_para("Text."))
        extractor = ConceptExtractor([FailingStrategy()], fail_fast=False)  # type: ignore[arg-type]
        cmap = extractor.extract(doc, [], [])
        assert cmap.concepts == []

    def test_strategy_failure_fail_fast_raises(self) -> None:
        class FailingStrategy:
            def extract(self, document, annotations, units):
                raise RuntimeError("boom")

        doc = _doc(_para("Text."))
        extractor = ConceptExtractor([FailingStrategy()], fail_fast=True)  # type: ignore[arg-type]

        with pytest.raises(RuntimeError, match="Strategy FailingStrategy failed"):
            extractor.extract(doc, [], [])

    def test_concept_aliases_preserved(self) -> None:
        c = Concept(
            name="AI",
            category=ConceptCategory.VOCABULARY,
            aliases=["artificial intelligence"],
        )
        extractor = ConceptExtractor()
        merged = extractor._deduplicate([c])
        assert merged[0].aliases == ["artificial intelligence"]

    def test_dedup_merges_aliases(self) -> None:
        c1 = Concept(
            name="ML",
            category=ConceptCategory.VOCABULARY,
            aliases=["machine learning"],
        )
        c2 = Concept(
            name="ML",
            category=ConceptCategory.VOCABULARY,
            aliases=["statistical learning"],
        )
        extractor = ConceptExtractor()
        merged = extractor._deduplicate([c1, c2])
        assert len(merged) == 1
        assert "machine learning" in merged[0].aliases
        assert "statistical learning" in merged[0].aliases
