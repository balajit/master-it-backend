"""Pipeline stage adapter — turns a web URL into a local PDF for the parser stage.

Phase 1 of the web-source integration: the stage scrapes *url* and returns the
path of the generated PDF. The orchestrator then feeds that path into the
standard file-based pipeline (``Parser2Adapter``).

Phase 2 (future): the same scraping layer will feed rendered HTML straight
into Docling to build a ``CanonicalDocument``, removing the PDF round-trip.
Only this stage changes; the orchestrator seam (``UrlToPdfSource``) stays.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from learning_platform.stages.html_parser.errors import HtmlScrapingError
from learning_platform.stages.html_parser.models import ScraperConfig
from learning_platform.stages.html_parser.scraper import scrape_url_to_pdf_bytes

_LOG = logging.getLogger(__name__)


class UrlPdfScraperStage:
    """Adapter from a web URL to a local PDF path (implements ``UrlToPdfSource``).

    Every ``scrape_to_pdf`` call runs its own Playwright browser session via
    ``asyncio.run``, so the synchronous method is safe to call from both the
    direct ``PipelineOrchestrator.run`` path and the threadpool-based async
    path. Only the first generated PDF is returned (single-page mode).
    """

    def __init__(self, config: ScraperConfig | None = None) -> None:
        self._config = config or ScraperConfig()
        self._config.output_dir.mkdir(parents=True, exist_ok=True)

    def scrape_to_pdf(self, url: str) -> str:
        """Scrape *url* and return the local path of the generated PDF.

        Raises
        ------
        HtmlScrapingError
            If the page cannot be scraped or no PDF is produced.
        """
        _LOG.info("UrlPdfScraperStage.scrape_to_pdf: %s", url)
        try:
            results = asyncio.run(scrape_url_to_pdf_bytes(url, walk_child_pages=False))
        except HtmlScrapingError:
            raise
        except Exception as exc:
            raise HtmlScrapingError(f"Failed to scrape {url}: {exc}") from exc

        if not results:
            raise HtmlScrapingError(f"No PDF generated for URL: {url}")

        pdf_path = Path(results[0].pdf_path)
        if not pdf_path.is_file():
            raise HtmlScrapingError(f"Scraper reported a PDF that does not exist: {pdf_path}")

        _LOG.info("UrlPdfScraperStage produced PDF: %s", pdf_path)
        return str(pdf_path)
