"""DefinitionDetector — finds term-definition pairs in document text."""

from __future__ import annotations

import re

from learning_platform.models.annotation import DefinitionAnnotation
from learning_platform.models.document import CanonicalDocument
from learning_platform.stages.enricher.detectors._helpers import find_pattern

# Pattern 1: Explicit labels
# Group 1: Optional term if inside label (e.g., "Definition (Photosynthesis): ...")
# Group 2: Explicit term after label (e.g., "Definition: Photosynthesis - ...")
# Group 3: Definition text
_EXPLICIT_DEFINITION_PATTERN = re.compile(
    r"(?:Definition|Def\.?|Define)\s*"
    r"(?:\([^\)]+\)|\d+[\.:)])?\s*"
    r"[:\-–—]\s*"
    r"(?:(?P<term>[A-Z][A-Za-z0-9_\s]{1,40})[\:\-–—]\s*)?"
    r"(?P<definition>.+?)(?:\n|$)",
    re.IGNORECASE,
)

# Pattern 2: Inline definitional verbs
# Excludes common pronouns and requires capitalized/multi-word concept terms
_INLINE_DEFINITION_PATTERN = re.compile(
    r"\b(?!(?:It|This|That|These|Those|There|He|She|They|We|You)\b)"  # Exclude pronouns
    r"(?P<term>[A-Z][a-zA-Z0-9_\-]*(?:\s+[A-Za-z0-9_\-]+){0,4})\s+"  # Term (1 to 5 words, starting capitalized)
    r"(?:is|are|refers to|is defined as|denotes|means)\s+"          # Definitional verbs
    r"(?P<definition>(?:a|an|the|any|every|a type of|a set of|a process of)?\s*[^.!?\n]{10,200}[.!?])", # Definition body
    re.IGNORECASE,
)


class DefinitionDetector:
    """Detects definition patterns in document text."""

    def detect(self, document: CanonicalDocument) -> list[DefinitionAnnotation]:
        definition_annotations: list[DefinitionAnnotation] = []
        seen_pairs: set[tuple[str, str]] = set()  # (node_id, term_lower) to prevent duplicate annotations

        # 1. Process explicit definition labels (High Confidence)
        for node, match in find_pattern(document, _EXPLICIT_DEFINITION_PATTERN):
            groups = match.groupdict()
            term = groups.get("term")
            definition_text = groups.get("definition", "").strip()

            # Fallback if term wasn't caught in the regex group
            if not term:
                # Attempt to extract leading word/phrase before a dash or colon in the definition snippet
                if " - " in definition_text:
                    term, definition_text = definition_text.split(" - ", 1)
                elif " — " in definition_text:
                    term, definition_text = definition_text.split(" — ", 1)
                else:
                    term = "Definition"

            term_clean = term.strip()
            dedup_key = (str(node.id), term_clean.lower())

            if dedup_key not in seen_pairs and len(definition_text) >= 5:
                seen_pairs.add(dedup_key)
                definition_annotations.append(
                    DefinitionAnnotation(
                        node_id=node.id,
                        term=term_clean,
                        definition_text=definition_text,
                        confidence=0.9,
                        detector="DefinitionDetector",
                    )
                )

        # 2. Process inline patterns (Medium Confidence)
        for node, match in find_pattern(document, _INLINE_DEFINITION_PATTERN):
            term = match.group("term").strip()
            definition_text = match.group("definition").strip()
            dedup_key = (str(node.id), term.lower())

            if dedup_key not in seen_pairs and len(definition_text) >= 10:
                seen_pairs.add(dedup_key)
                definition_annotations.append(
                    DefinitionAnnotation(
                        node_id=node.id,
                        term=term,
                        definition_text=definition_text,
                        confidence=0.7,
                        detector="DefinitionDetector",
                    )
                )

        return definition_annotations