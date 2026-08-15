from __future__ import annotations

import re
from collections import defaultdict
from uuid import UUID

from learning_platform.models.annotation import (
    Annotation,
    DefinitionAnnotation,
    EquationAssociationAnnotation,
    KeyTermAnnotation,
    ObjectiveAnnotation,
)
from learning_platform.models.concept import (
    Concept,
    ConceptCategory,
    ConceptMap,
    ConceptRelationship,
    RelationType,
)
from learning_platform.models.document import CanonicalDocument, Equation, Definition
from learning_platform.stages.enricher.detectors._helpers import plain_text
from learning_platform.models.learning_unit import LearningUnit


class RuleBasedConceptExtractor:
    """Rule-based implementation of the ConceptExtractor Protocol."""

    def extract(
            self,
            document: CanonicalDocument,
            annotation_list: list[Annotation],
            units: list[LearningUnit] | None,  # Accepts LearningUnit list if populated
    ) -> ConceptMap:
        """Extracts domain concepts from document, annotations, and learning units."""
        concepts_by_name: dict[str, Concept] = {}
        node_map = document.node_map if hasattr(document, "node_map") else {n.id: n for n in document.nodes}

        # Helper to merge or create concepts
        def add_or_update_concept(
                name: str,
                category: ConceptCategory,
                node_id: UUID | None = None,
                aliases: list[str] | None = None,
        ) -> Concept|None:
            clean_name = name.strip()
            if not clean_name:
                return None

            key = clean_name.lower()
            if key in concepts_by_name:
                concept = concepts_by_name[key]
                if node_id and node_id not in concept.source_node_ids:
                    concept.source_node_ids.append(node_id)
                if aliases:
                    for alias in aliases:
                        if alias not in concept.aliases and alias.lower() != key:
                            concept.aliases.append(alias)
                return concept
            else:
                concept = Concept(
                    name=clean_name,
                    category=category,
                    aliases=aliases or [],
                    source_node_ids=[node_id] if node_id else [],
                )
                concepts_by_name[key] = concept
                return concept

        # 1. Process Structural Document Nodes (FORMULA & DEFINITION)
        for node in document.nodes:
            content = node.content

            if isinstance(content, Equation):
                label = content.label.strip() or f"Equation (Page {node.page})"
                add_or_update_concept(label, ConceptCategory.FORMULA, node_id=node.id)

            elif isinstance(content, Definition):
                term = content.term.strip()
                if term:
                    add_or_update_concept(term, ConceptCategory.DEFINITION, node_id=node.id)

        # 2. Process Detector Annotations
        for ann in annotation_list:
            if isinstance(ann, DefinitionAnnotation):
                if ann.term:
                    add_or_update_concept(ann.term, ConceptCategory.DEFINITION, node_id=ann.node_id)

            elif isinstance(ann, KeyTermAnnotation):
                if ann.term:
                    add_or_update_concept(ann.term, ConceptCategory.VOCABULARY, node_id=ann.node_id)

            elif isinstance(ann, ObjectiveAnnotation):
                if ann.objective_text:
                    add_or_update_concept(
                        ann.objective_text[:60] + "...",
                        ConceptCategory.SKILL,
                        node_id=ann.node_id
                    )

            elif isinstance(ann, EquationAssociationAnnotation):
                if ann.label:
                    add_or_update_concept(ann.label, ConceptCategory.FORMULA, node_id=ann.node_id)

        # 3. Rule/Regex Matching over Document Plain Text (RULE, PROCESS, FACT, CONCEPT)
        rule_pattern = re.compile(r"\b(?:Rule|Theorem|Law|Axiom)\s*\d*[:\-–—]?\s*([A-Z][^\n.]+)", re.I)
        proc_pattern = re.compile(r"\b(?:Step\s*\d+|Algorithm|Procedure)\s*[:\-–—]?\s*([A-Z][^\n.]+)", re.I)

        for node in document.nodes:
            text = plain_text(node)
            if not text:
                continue

            for match in rule_pattern.finditer(text):
                add_or_update_concept(match.group(1)[:50], ConceptCategory.RULE, node_id=node.id)

            for match in proc_pattern.finditer(text):
                add_or_update_concept(match.group(1)[:50], ConceptCategory.PROCESS, node_id=node.id)

        # 4. Calculate Mention Counts and Importance Scores
        # Join full document text for global mention counting
        full_text = " ".join(plain_text(n) for n in document.nodes)

        max_mentions = 1
        for concept in concepts_by_name.values():
            # Count exact matches of canonical name + aliases
            names_to_check = [concept.name] + concept.aliases
            count = 0
            for name in names_to_check:
                if name:
                    count += len(re.findall(rf"\b{re.escape(name)}\b", full_text, re.IGNORECASE))

            concept.mention_count = max(count, len(concept.source_node_ids))
            if concept.mention_count > max_mentions:
                max_mentions = concept.mention_count

        # Normalize importance score in [0.0, 1.0]
        for concept in concepts_by_name.values():
            concept.importance = round(concept.mention_count / max_mentions, 2)

        # 5. Discover Relationships (Co-occurrence / Derived From)
        relationships: list[ConceptRelationship] = []
        node_to_concepts = defaultdict(list)

        for concept in concepts_by_name.values():
            for nid in concept.source_node_ids:
                node_to_concepts[nid].append(concept)

        # Link concepts that appear in the exact same node (Co-occurrence)
        seen_rel_pairs = set()
        for nid, node_concepts in node_to_concepts.items():
            if len(node_concepts) > 1:
                for i in range(len(node_concepts)):
                    for j in range(i + 1, len(node_concepts)):
                        c1, c2 = node_concepts[i], node_concepts[j]
                        pair_key = (c1.id, c2.id)

                        if pair_key not in seen_rel_pairs:
                            seen_rel_pairs.add(pair_key)

                            # Assign relationship type based on category
                            rel_type = RelationType.RELATES_TO
                            if c1.category == ConceptCategory.DEFINITION and c2.category == ConceptCategory.VOCABULARY:
                                rel_type = RelationType.DERIVED_FROM
                            elif c1.category == ConceptCategory.FORMULA and c2.category == ConceptCategory.CONCEPT:
                                rel_type = RelationType.USED_IN

                            relationships.append(
                                ConceptRelationship(
                                    source_id=c1.id,
                                    target_id=c2.id,
                                    relation_type=rel_type,
                                    weight=0.8,
                                )
                            )

        return ConceptMap(
            concepts=list(concepts_by_name.values()),
            relationships=relationships
        )