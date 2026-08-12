"""HTML scraper stage.

Phase 1: scrape a web URL into a local PDF (``UrlPdfScraperStage``) that the
standard file-based pipeline parses with ``Parser2Adapter``.

Phase 2 (future): the same Playwright scraping layer feeds rendered HTML
straight into Docling (``playwright_bs_parser``) to produce a
``CanonicalDocument``, skipping the PDF translation.
"""

from __future__ import annotations

from learning_platform.stages.html_parser.errors import HtmlScrapingError
from learning_platform.stages.html_parser.models import (
    ExtractedPageData,
    ProcessingResult,
    ScraperConfig,
)
from learning_platform.stages.html_parser.scraper import (
    check_url_reachable,
    scrape_url_to_pdf_bytes,
    url_to_filename,
)
from learning_platform.stages.html_parser.stage import UrlPdfScraperStage

__all__ = [
    "ExtractedPageData",
    "HtmlScrapingError",
    "ProcessingResult",
    "ScraperConfig",
    "UrlPdfScraperStage",
    "check_url_reachable",
    "scrape_url_to_pdf_bytes",
    "url_to_filename",
]
