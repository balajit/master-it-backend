"""URL-aware parser — dispatches to HTML scraper or file parser.

Uses ``playwright_bs_parser.scrape_url_to_canonical_document`` for http(s) URLs
and ``Parser2Adapter`` for local files. Implements ``AbstractParser`` so the
orchestrator's ``url_source`` seam is no longer needed.
"""

from __future__ import annotations

import asyncio
import logging

from learning_platform.models.document import DocumentEnvelope
from learning_platform.stages.parser2.docling_pymupdf_adapter import Parser2Adapter

_LOG = logging.getLogger(__name__)


def _is_url_source(path: str) -> bool:
    from urllib.parse import urlparse as _urlparse

    parsed = _urlparse(path)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


class UrlAwareParser:
    """Dispatches URL sources to the HTML parser, file sources to Parser2."""

    def __init__(
        self,
        file_parser: Parser2Adapter | None = None,
        walk_child_pages: bool = True,
    ) -> None:
        self._file_parser = file_parser or Parser2Adapter()
        self._walk_child_pages = walk_child_pages

    def parse(self, source: str) -> DocumentEnvelope:
        if _is_url_source(source):
            _LOG.info("UrlAwareParser: routing URL to playwright_bs_parser: %s", source)
            _LOG.debug(
                "UrlAwareParser: source=%s walk_child_pages=%s",
                source,
                self._walk_child_pages,
            )
            # playwright_bs_parser is async; run it synchronously
            from learning_platform.stages.html_parser.playwright_bs_parser import (
                scrape_url_to_canonical_document,
            )

            try:
                envelope: DocumentEnvelope = asyncio.run(
                    scrape_url_to_canonical_document(
                        source, walk_child_pages=self._walk_child_pages
                    )
                )
            except Exception as exc:
                _LOG.exception("URL parsing failed for %s: %s", source, exc)
                raise
            if _LOG.isEnabledFor(logging.DEBUG):
                _LOG.debug(
                    "UrlAwareParser: parsed %d documents from URL %s",
                    len(envelope.documents),
                    source,
                )
            return envelope

        _LOG.debug("UrlAwareParser: routing file to Parser2Adapter: %s", source)
        return self._file_parser.parse(source)

    def supports(self, source: str) -> bool:
        if _is_url_source(source):
            return True
        return self._file_parser.supports(source)

    def confidence(self, source: str) -> float:
        if _is_url_source(source):
            return 0.95
        return self._file_parser.confidence(source)
