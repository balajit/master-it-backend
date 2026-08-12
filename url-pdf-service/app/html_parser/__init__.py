"""HTML scraper stage for the url-pdf-service.

A self-contained copy of ``learning_platform.stages.html_parser`` so the
microservice can run the new Docling-based extraction pipeline without
depending on the main application package.
"""

from __future__ import annotations

from app.html_parser.errors import HtmlScrapingError
from app.html_parser.models import (
    ExtractedPageData,
    ProcessingResult,
    ScraperConfig,
)
from app.html_parser.scraper import (
    check_url_reachable,
    discover_universal_structure,
    scrape_url_to_pdf_bytes,
    url_to_filename,
)

__all__ = [
    "ExtractedPageData",
    "HtmlScrapingError",
    "ProcessingResult",
    "ScraperConfig",
    "check_url_reachable",
    "discover_universal_structure",
    "scrape_url_to_pdf_bytes",
    "url_to_filename",
]
