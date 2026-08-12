"""Playwright-based URL scraper and PDF generator.

Rendering is delegated to the Docling-backed ``app.html_parser`` pipeline
(clean-article extraction, Docling Markdown export, Playwright PDF export).
Discovered documentation pages are merged into a single book with a nested
outline, so the service still returns one PDF per request.

SETUP NOTE
----------
Before running this service, install the Chromium browser:
    uv run playwright install chromium --with-deps

In Docker this is handled by the Dockerfile automatically.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from fastapi import HTTPException
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

from app.html_parser.errors import HtmlScrapingError
from app.html_parser.extractor import DocumentPipelineService
from app.html_parser.models import ScraperConfig
from app.html_parser.scraper import (
    check_url_reachable as html_check_url_reachable,
)
from app.html_parser.scraper import (
    discover_universal_structure,
)
from app.html_parser.scraper import (
    url_to_filename as html_url_to_filename,
)

_LOG = logging.getLogger(__name__)

OUTPUT_DIR = Path("created_pdfs")


def _normalize_url(url: str, base_url: str | None = None) -> str:
    """Normalize a URL for deduplication and cross-referencing."""
    if base_url:
        url = urljoin(base_url, url)
    parsed = urlparse(url)
    path = parsed.path.removesuffix("/")
    if not parsed.netloc:
        return path
    return f"{parsed.scheme}://{parsed.netloc.lower()}{path}"


def _tree_page_count(tree: dict[str, Any]) -> int:
    """Return the number of discovered pages in a navigation tree."""
    return sum(len(group["pages"]) for unit in tree["units"] for group in unit["groups"])


def _fallback_tree(url: str) -> dict[str, Any]:
    """Build a single-page tree when navigation discovery finds no pages."""
    return {
        "start_url": url,
        "units": [
            {
                "unit_title": "Unit: Main Documentation",
                "groups": [
                    {
                        "group_title": "Overview",
                        "pages": [{"title": "Overview", "url": _normalize_url(url)}],
                    }
                ],
            }
        ],
    }


def _flatten_pages(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten the navigation tree into its page items."""
    return [
        page_item
        for unit in tree["units"]
        for group in unit["groups"]
        for page_item in group["pages"]
    ]


# =====================================================================
# PHASE 3: NESTED MERGE & LINK REWRITING
# =====================================================================


def merge_tree_to_book(tree: dict[str, Any], output_filename: Path) -> bytes:
    """Merge per-page PDFs into a single book with a nested outline."""
    _LOG.info("Merging PDFs into structured book: %s", output_filename)

    base_url: str = str(tree.get("start_url", "")) or ""

    total_pages = _tree_page_count(tree)
    if total_pages == 0:
        raise HTTPException(
            status_code=500,
            detail="No pages were available to merge into a PDF book.",
        )

    merger = PdfWriter()
    url_to_page_map: dict[str, int] = {}
    current_page_idx: int = 0

    for unit in tree["units"]:
        unit_bookmark = merger.add_outline_item(
            title=unit["unit_title"],
            page_number=current_page_idx,
        )

        for group in unit["groups"]:
            group_bookmark = merger.add_outline_item(
                title=group["group_title"],
                page_number=current_page_idx,
                parent=unit_bookmark,
            )

            for page_item in group["pages"]:
                url: str = page_item["url"]
                pdf_path = page_item.get("pdf_path")

                if pdf_path and Path(pdf_path).exists():
                    url_to_page_map[_normalize_url(url)] = current_page_idx
                    merger.append(str(pdf_path))

                    merger.add_outline_item(
                        title=page_item["title"],
                        page_number=current_page_idx,
                        parent=group_bookmark,
                    )

                    reader = PdfReader(str(pdf_path))
                    current_page_idx += len(reader.pages)

    merger.write(output_filename)
    merger.close()

    _LOG.info("Rewriting inline web links to internal PDF bookmarks...")
    reader = PdfReader(output_filename)
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)

    for pdf_page in writer.pages:
        annots = pdf_page.get("/Annots")
        if not annots:
            continue
        annots_array = annots.get_object() if hasattr(annots, "get_object") else annots
        if not annots_array:
            continue
        for annot_ref in annots_array:
            try:
                annot = annot_ref.get_object() if hasattr(annot_ref, "get_object") else annot_ref
                if not annot or annot.get("/Subtype") != "/Link":
                    continue
                action = annot.get("/A")
                if not action or action.get("/S") != "/URI":
                    continue
                target_url: str = str(action.get("/URI", "")).split("#")[0]
                norm_target = _normalize_url(target_url, base_url or None)
                if norm_target in url_to_page_map:
                    target_page_ref = writer.pages[url_to_page_map[norm_target]].indirect_reference

                    dest = ArrayObject([target_page_ref, NameObject("/Fit")])
                    goto_action = DictionaryObject(
                        {
                            NameObject("/S"): NameObject("/GoTo"),
                            NameObject("/D"): dest,
                        }
                    )
                    annot[NameObject("/A")] = goto_action
            except (
                PdfReadError,
                AttributeError,
                IndexError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                _LOG.debug("Skipping annotation rewrite on a page: %s", exc)
                continue

    with open(output_filename, "wb") as f:
        writer.write(f)
    _LOG.info("Master documentation book generated at: %s", output_filename)

    buffer = io.BytesIO()
    writer.write(buffer)

    return buffer.getvalue()


# =====================================================================
# MAIN PIPELINE
# =====================================================================


async def scrape_url_to_pdf_bytes(url: str, walk_child_pages: bool = True) -> bytes:
    """Scrape a URL and return PDF bytes via the Docling-backed pipeline."""
    config = ScraperConfig(output_dir=OUTPUT_DIR)
    service = DocumentPipelineService(config)

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
            context = await browser.new_context(
                viewport={"width": config.viewport_width, "height": config.viewport_height}
            )
            try:
                if not walk_child_pages:
                    _LOG.info("Single page mode requested for: %s", url)
                    page_data = await service.extract_page_data(url, context)
                    result = await service.render_and_export(
                        page_data, context, html_url_to_filename(url)
                    )
                    return await asyncio.to_thread(result.pdf_path.read_bytes)

                # PHASE 1: DISCOVER SITE TREE
                discovery_page = await context.new_page()
                tree = await discover_universal_structure(discovery_page, url)
                await discovery_page.close()

                # Fall back to the start URL if nothing was discovered
                if _tree_page_count(tree) == 0:
                    _LOG.warning(
                        "No documentation pages discovered; falling back to start URL only"
                    )
                    tree = _fallback_tree(url)

                # PHASE 2: PARALLEL EXTRACTION & RENDERING
                all_page_items = _flatten_pages(tree)
                page_count = len(all_page_items)
                _LOG.info(
                    "Phase 2: converting %d documentation pages via Docling pipeline", page_count
                )

                semaphore = asyncio.Semaphore(4)

                async def process_item(item: dict[str, Any]) -> bool:
                    async with semaphore:
                        try:
                            item_url = item["url"]
                            page_data = await service.extract_page_data(item_url, context)
                            result = await service.render_and_export(
                                page_data, context, html_url_to_filename(item_url)
                            )
                            item["pdf_path"] = str(result.pdf_path)
                            return True
                        except Exception as exc:  # noqa: BLE001
                            _LOG.warning("Failed processing page %s: %s", item["url"], exc)
                            item["pdf_path"] = None
                            return False

                results = await asyncio.gather(*(process_item(item) for item in all_page_items))
                successful = sum(1 for r in results if r)

                if successful == 0:
                    raise HTTPException(
                        status_code=500,
                        detail="All page conversions failed; no PDF could be generated.",
                    )

                _LOG.info(
                    "Phase 2 complete: %d/%d pages rendered successfully", successful, page_count
                )
            finally:
                await browser.close()

        # PHASE 3: MERGE INTO MASTER PDF BOOK WITH FULL OUTLINE
        final_pdf_path = OUTPUT_DIR / url_to_filename(url)
        return await asyncio.to_thread(merge_tree_to_book, tree, final_pdf_path)

    except PlaywrightTimeoutError:
        raise HTTPException(
            status_code=408,
            detail=(
                f"Page load timed out after 30 seconds for URL: {url}. "
                "The page may be too slow or unavailable."
            ),
        ) from None
    except PlaywrightError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not load page: {exc}",
        ) from exc
    except HtmlScrapingError as exc:
        raise HTTPException(
            status_code=exc.status_code or 500,
            detail=str(exc),
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"PDF generation failed: {exc}",
        ) from exc


# ── URL slug helper ────────────────────────────────────────────────────────────


def url_to_filename(url: str) -> str:
    parsed = urlparse(url)
    raw = f"{parsed.netloc}{parsed.path}"
    slug = re.sub(r"[^a-zA-Z0-9]", "_", raw)
    slug = re.sub(r"_+", "_", slug)
    slug = slug.strip("_")
    if len(slug) > 100:
        slug = slug[:100].rstrip("_")
    return f"{slug}.pdf" if slug else "document.pdf"


# ── Reachability check ─────────────────────────────────────────────────────────


async def check_url_reachable(url: str) -> None:
    """Verify target host reachability; raise HTTP 400 on failure."""
    try:
        await html_check_url_reachable(url)
    except HtmlScrapingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
