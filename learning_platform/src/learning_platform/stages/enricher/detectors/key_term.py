"""KeyTermDetector — finds important terms that should be highlighted."""

from __future__ import annotations

from collections import defaultdict
import re

from keybert import KeyBERT
from learning_platform.models.annotation import KeyTermAnnotation
from learning_platform.models.document import (
    CanonicalDocument, Heading, Paragraph, ListBlock, TextItem, NodeType)

from learning_platform.stages.enricher.detectors._helpers import plain_text



_BOLD_PATTERN = re.compile(r"\*\*(.+?)\b\*\*")
_DEFINITION_SITE_PATTERN = re.compile(
    r"(\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*)\s+"
    r"(?:is|are|refers to|means|denotes|is defined as)\s+",
    re.IGNORECASE,
)


class KeyTermDetector:
    """Detects key terms marked bold or appearing at definition sites."""

    def detect(self, document: CanonicalDocument) -> list[KeyTermAnnotation]:
        annotations: list[KeyTermAnnotation] = []
        seen_terms: set[str] = set()

        for node in document.nodes:
            if not isinstance(node.content, (Paragraph, Heading)):
                continue

            text = plain_text(node)
            if not text:
                continue

            for match in _BOLD_PATTERN.finditer(text):
                term = match.group(1).strip()
                if term and term.lower() not in seen_terms:
                    seen_terms.add(term.lower())
                    annotations.append(
                        KeyTermAnnotation(
                            node_id=node.id,
                            term=term,
                            context_text=text,
                            confidence=0.9,
                            detector="KeyTermDetector",
                        )
                    )

            for match in _DEFINITION_SITE_PATTERN.finditer(text):
                term = match.group(1).strip()
                if term and term.lower() not in seen_terms:
                    seen_terms.add(term.lower())
                    annotations.append(
                        KeyTermAnnotation(
                            node_id=node.id,
                            term=term,
                            context_text=text,
                            confidence=0.7,
                            detector="KeyTermDetector",
                        )
                    )

        return annotations


# Import your Canonical Document Pydantic models here
# from canonical_model import CanonicalDocument, NodeType, Heading, Paragraph, ListBlock, TextItem

def extract_keywords_from_canonical_doc(
        doc: CanonicalDocument, top_n_keywords: int = 8
) -> dict[int, dict[str, list[tuple[str, float]]]]:
    """
    Extracts keywords for each section on each page of a CanonicalDocument.

    Returns:
        dict: { page_number: { section_heading: [ (keyword, score), ... ] } }
    """
    # Structure: page_data[page_num][heading_text] -> list of text strings
    page_data: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    current_heading = "Introduction / General"

    # Iterate through pre-ordered flat list of document nodes
    for node in doc.nodes:
        # Ignore nodes that don't belong to a valid page
        if node.page <= 0:
            continue

        text = plain_text(node)
        if not text:
            continue

        content = node.content

        # 1. Update active heading when encountering a Heading node
        if content.type == NodeType.HEADING:
            # StyledText.plain_text handles string concatenation across runs
            heading_str = text
            if heading_str:
                current_heading = heading_str
                # Ensure the section entry exists for this page
                page_data[node.page].setdefault(current_heading, [])

        page_data[node.page][current_heading].append(text)

    # Initialize KeyBERT
    kw_model = KeyBERT()

    # Structure results: {page_no: {section_title: [(keyword, score)]}}
    results: dict[int, dict[str, list[tuple[str, float]]]] = {}

    for page_no, sections in sorted(page_data.items()):
        results[page_no] = {}

        for heading, text_chunks in sections.items():
            full_section_text = " ".join(text_chunks).strip()

            # Skip empty sections
            if not full_section_text:
                results[page_no][heading] = []
                continue

            # Extract keywords using KeyBERT
            keywords = kw_model.extract_keywords(
                full_section_text,
                keyphrase_ngram_range=(1, 2),
                stop_words="english",
                top_n=top_n_keywords
            )

            results[page_no][heading] = keywords

    return results


# ── Example Usage ──
# extracted_results = extract_keywords_from_canonical_doc(my_canonical_doc)
# for page, sections in extracted_results.items():
#     print(f"--- Page {page} ---")
#     for section, kws in sections.items():
#         print(f" Section: {section}")
#         for word, score in kws:
#             print(f"   • {word} ({score:.4f})")