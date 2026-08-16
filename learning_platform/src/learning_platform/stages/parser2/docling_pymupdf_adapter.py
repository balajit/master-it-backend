"""Parser2 adapter — simplified Docling + PyMuPDF parser implementing AbstractParser.

This adapter uses the ``DoclingPyMuPDFMerger`` pattern to parse documents:
1. Run Docling conversion for semantic structure
2. For PDFs, correlate with PyMuPDF for font/vector-line enrichment
3. Direct-map Docling items to canonical DocumentNode types (no synthetics)
4. Build tree from parent-child relationships

The adapter implements the ``AbstractParser`` protocol.
"""

from __future__ import annotations

import logging
from pathlib import Path

from learning_platform import DocumentNode
from learning_platform.models.document import (
    CanonicalDocument,
    DocumentEnvelope,
    DocumentMetadata,
)
from learning_platform.stages.parser2.docling_node_mapper import build_document_tree
from learning_platform.stages.parser2.docling_pymupdf_merger import DoclingPyMuPDFMerger

_LOG = logging.getLogger(__name__)

_SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
        ".doc",
        ".xls",
        ".ppt",
        ".odt",
        ".ods",
        ".odp",
        ".epub",
        ".md",
        ".asciidoc",
        ".adoc",
        ".html",
        ".htm",
        ".xhtml",
        ".csv",
        ".txt",
        ".xml",
        ".png",
        ".jpg",
        ".jpeg",
        ".tiff",
        ".tif",
        ".bmp",
        ".webp",
    }
)


class Parser2Adapter:
    """Simplified parser using DoclingPyMuPDFMerger pattern.

    This adapter implements the ``AbstractParser`` protocol with:
    - Zero configuration (no OCR strategy, no multi-pass, no hybrid merge)
    - Direct type mapping (paragraph→paragraph, heading→heading, etc.)
    - No synthetic inference (no question promotion, no TOC generation)
    - PyMuPDF enrichment for PDFs (fonts, vector lines)

    The adapter satisfies the ``AbstractParser`` protocol.
    """

    def parse(self, source: str) -> DocumentEnvelope:
        """Convert *source* into a ``DocumentEnvelope``.

        Parameters
        ----------
        source : str
            Path to the source file.

        Returns
        -------
        DocumentEnvelope
            An envelope containing the parsed canonical document.
        """
        _LOG.info("Parser2Adapter.parse: %s", source)

        # Use context manager to ensure proper cleanup
        with DoclingPyMuPDFMerger(source) as merger:
            if _LOG.isEnabledFor(logging.DEBUG):
                _LOG.debug(
                    "Parser2Adapter: merger title=%s page_count=%d",
                    merger.title,
                    merger.page_count,
                )
            # Build bridge tree then map into canonical DocumentNode tree.
            bridge = merger.build_bridge_tree()
            if _LOG.isEnabledFor(logging.DEBUG):
                _LOG.debug(
                    "Parser2Adapter: bridge tree root=%s page_count=%d",
                    bridge.root.name,
                    bridge.page_count,
                )
            root_node = build_document_tree(bridge=bridge, source=source)

            # Extract document metadata
            title = merger.title or Path(source).stem
            page_count = merger.page_count

        all_nodes = _flatten_tree(root_node)

        doc = CanonicalDocument(
            source=str(source),
            title=title,
            metadata=DocumentMetadata(
                title=title,
                file_type=Path(source).suffix.lstrip("."),
                page_count=page_count,
                custom={"parser": "parser2"},
            ),
            nodes=all_nodes,
        )

        doc.rebuild_index()

        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "Parser2Adapter: built document title=%s nodes=%d",
                title,
                len(all_nodes),
            )

        return DocumentEnvelope(source=str(source), documents=[doc])


    def supports(self, source: str) -> bool:
        """Return ``True`` if *source* has a supported extension.

        Parameters
        ----------
        source : str
            Path to the source file.

        Returns
        -------
        bool
            True if the file extension is supported.
        """
        return Path(source).suffix.lower() in _SUPPORTED_EXTENSIONS

    def confidence(self, source: str) -> float:
        """Return a confidence score for parsing the source.

        Parameters
        ----------
        source : str
            Path to the source file.

        Returns
        -------
        float
            Confidence score between 0.0 and 1.0.
        """
        ext = Path(source).suffix.lower()
        if ext in {".pdf", ".docx"}:
            return 0.95
        if ext in {".pptx", ".xlsx"}:
            return 0.85
        if ext in {".html", ".htm", ".md"}:
            return 0.70
        if ext in {".txt", ".csv", ".xml"}:
            return 0.40
        return 0.0

@staticmethod
def _flatten_tree(node: DocumentNode) -> list[DocumentNode]:
    """Traverse the node tree in pre-order to preserve bridge node sequence."""
    flat_list = [node]
    for child in node.children:
        flat_list.extend(_flatten_tree(child))
    return flat_list
