"""Playwright-based URL scraper and PDF generator.

SETUP NOTE
----------
Before running this service, install the Chromium browser:
    uv run playwright install chromium --with-deps

In Docker this is handled by the Dockerfile automatically.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import markdown
from fastapi import HTTPException
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

_LOG = logging.getLogger(__name__)

OUTPUT_DIR = Path("created_pdfs")

TREE_CACHE_FILE = OUTPUT_DIR / "universal_navigation_tree.json"

SAFE_PRINT_CSS = """
    /* Hide top-level structural elements only */
    body > header, body > nav, body > footer, body > aside,
    nav[aria-label], [role="banner"], [role="navigation"], [role="contentinfo"],
    .AskDocs, iframe, button {
        display: none !important;
    }

    /* Force the main documentation body to render full width and unclipped */
    main, article, [role="main"] {
        display: block !important;
        visibility: visible !important;
        width: 100% !important;
        max-width: 100% !important;
        margin: 0 !important;
        padding: 10px !important;
        position: static !important;
        overflow: visible !important;
    }
"""

PDF_MARGIN: dict[str, str] = {"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"}

STYLED_PAGE_TEMPLATE = """<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        body {{ font-family: system-ui, -apple-system, sans-serif; line-height: 1.6; padding: 30px; color: #222; }}
        pre, code {{ background: #f4f4f4; padding: 4px 8px; border-radius: 4px; font-family: monospace; }}
        pre code {{ display: block; padding: 12px; overflow-x: auto; }}
        table {{ border-collapse: collapse; width: 100%; margin: 20px 0; }}
        th, td {{ border: 1px solid #ddd; padding: 8px 12px; text-align: left; }}
    </style>
</head>
<body>{body_html}</body>
</html>
"""


def _write_tree_cache(tree: dict[str, Any]) -> None:
    """Persist the discovered navigation tree under the processing directory."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(TREE_CACHE_FILE, "w") as f:
        json.dump(tree, f, indent=2)


# =====================================================================
# PHASE 1: UNIVERSAL TREE DISCOVERY WITH LOGIN EXCLUSION
# =====================================================================


async def discover_universal_structure(page: Page, start_url: str) -> dict[str, Any]:
    """Extract top header navigation tabs and sidebar hierarchy while
    dynamically filtering out authentication, console, and non-doc links.
    """
    _LOG.info("Phase 1: discovering navigation hierarchy from %s", start_url)
    await page.goto(start_url, wait_until="networkidle", timeout=30000)

    parsed_start = urlparse(start_url)
    base_domain = f"{parsed_start.scheme}://{parsed_start.netloc}"

    # 1. Extract Top Header Navigation Tabs (Units)
    top_tabs: list[dict[str, str]] = await page.evaluate(
        """
        ({ baseDomain }) => {
            const headerNav = document.querySelector('header, nav[aria-label*="main"i], nav[class*="top"i], [role="banner"]');
            if (!headerNav) return [];

            // General Regex for Non-Documentation / Account Links
            const EXCLUDE_REGEX = /log\\s*in|sign\\s*in|sign\\s*up|console|dashboard|pricing|billing|settings|account|register|contact/i;

            const anchors = Array.from(headerNav.querySelectorAll('a[href]'));

            return anchors.map(a => {
                const href = a.getAttribute('href') || '';
                const title = a.innerText.trim();
                return { title, href };
            }).filter(item => {
                if (!item.title || !item.href) return false;

                // Exclude links matching account/auth patterns in URL or label text
                if (EXCLUDE_REGEX.test(item.title) || EXCLUDE_REGEX.test(item.href)) {
                    return false;
                }

                // Ensure link belongs to base domain
                if (item.href.startsWith('http') && !item.href.includes(baseDomain)) {
                    return false;
                }

                return true;
            });
        }
        """,
        {"baseDomain": base_domain},
    )

    # Fallback if no valid documentation tabs remain in header
    if not top_tabs:
        top_tabs = [{"title": "Main Documentation", "href": start_url}]

    tree: dict[str, Any] = {"units": []}
    visited_urls: set[str] = set()

    # 2. Visit each Top Tab to extract its unique sidebar structure
    for tab in top_tabs:
        tab_title: str = tab["title"] or "Documentation Section"
        tab_href: str = tab["href"]
        target_url: str = urljoin(base_domain, tab_href).split("#")[0]

        _LOG.info("Processing unit/tab '%s' -> %s", tab_title, target_url)

        try:
            await page.goto(target_url, wait_until="networkidle", timeout=20000)
        except PlaywrightError as exc:
            _LOG.warning("Skipping %s due to load issue: %s", tab_title, exc)
            continue

        # Extract Sidebar Groups & Links using DOM positioning
        sidebar_groups: list[dict[str, Any]] = await page.evaluate(
            """
            ({ baseDomain }) => {
                const EXCLUDE_REGEX = /log\\s*in|sign\\s*in|sign\\s*up|console|dashboard|pricing|billing|settings|account|register/i;

                const sidebar = document.querySelector('aside, nav[aria-label*="sidebar"i], nav[class*="sidebar"i], [class*="sidebar"i], [class*="drawer"i]');
                if (!sidebar) return [];

                const results = [];
                const headers = Array.from(sidebar.querySelectorAll('h2, h3, h4, h5, [class*="group"i] > *:first-child, [class*="header"i], [class*="title"i]'));

                if (headers.length > 0) {
                    headers.forEach(header => {
                        const title = header.innerText.trim();
                        if (!title || EXCLUDE_REGEX.test(title)) return;

                        const container = header.closest('div, section, ul, li') || header.parentElement;
                        const links = Array.from(container.querySelectorAll('a[href]'));

                        const items = links.map(a => ({
                            title: a.innerText.trim(),
                            href: a.getAttribute('href') || ''
                        })).filter(i => i.title && i.href && !EXCLUDE_REGEX.test(i.title) && !EXCLUDE_REGEX.test(i.href));

                        if (items.length > 0) {
                            results.push({ group_title: title, items });
                        }
                    });
                }

                // Fallback: Gather all sidebar links if no section headings exist
                if (results.length === 0) {
                    const allLinks = Array.from(sidebar.querySelectorAll('a[href]'));
                    results.push({
                        group_title: "General Topics",
                        items: allLinks.map(a => ({
                            title: a.innerText.trim(),
                            href: a.getAttribute('href') || ''
                        })).filter(i => i.title && i.href && !EXCLUDE_REGEX.test(i.title) && !EXCLUDE_REGEX.test(i.href))
                    });
                }

                return results;
            }
            """,
            {"baseDomain": base_domain},
        )

        unit_entry: dict[str, Any] = {"unit_title": f"Unit: {tab_title}", "groups": []}

        for group in sidebar_groups:
            group_title: str = group["group_title"]
            group_pages: list[dict[str, str]] = []

            for item in group["items"]:
                href: str = item["href"]
                if href.startswith(("#", "javascript:", "mailto:")):
                    continue

                full_url: str = urljoin(base_domain, href).split("#")[0]

                # Scope & Duplicate Check
                if base_domain in full_url and full_url not in visited_urls:
                    visited_urls.add(full_url)
                    group_pages.append({"title": item["title"], "url": full_url})

            if group_pages:
                unit_entry["groups"].append({"group_title": group_title, "pages": group_pages})

        if unit_entry["groups"]:
            tree["units"].append(unit_entry)

    # Cache structured navigation tree
    await asyncio.to_thread(_write_tree_cache, tree)

    _LOG.info("Discovery complete: mapped %d documentation pages", len(visited_urls))
    return tree


# =====================================================================
# PHASE 2: CONVERT PAGES TO PDF
# =====================================================================


def _is_text_content(url: str, content_type: str) -> bool:
    """Return True for raw markdown/text URLs (by content-type or extension)."""
    return (
        "text/markdown" in content_type
        or "text/plain" in content_type
        or url.endswith((".md", ".txt"))
    )


def _is_pdf_content(url: str, content_type: str) -> bool:
    """Return True for binary PDF URLs (by content-type or extension)."""
    return "application/pdf" in content_type or url.endswith(".pdf")


async def _fetch_text(url: str) -> str:
    """Download a raw text/markdown resource as a string."""
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
        text_resp = await client.get(url)
        return text_resp.text


def _render_body_html(raw_text: str, content_type: str, url: str) -> str:
    """Convert raw markdown/plain text to body HTML for embedding."""
    if url.endswith(".md") or "markdown" in content_type:
        return markdown.markdown(raw_text, extensions=["fenced_code", "tables"])
    return (
        f"<pre style='white-space: pre-wrap; font-family: monospace;'>{html.escape(raw_text)}</pre>"
    )


def _wrap_in_styled_page(body_html: str) -> str:
    """Wrap body HTML in a standalone styled document."""
    return STYLED_PAGE_TEMPLATE.format(body_html=body_html)


async def _download_pdf(url: str, output_path: Path) -> None:
    """Download a binary PDF attachment directly to disk."""
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        pdf_resp = await client.get(url)
        await asyncio.to_thread(output_path.write_bytes, pdf_resp.content)


async def convert_url_to_pdf(
    page: Page, url: str, output_dir: Path, walk_child_pages: bool
) -> Path | None:
    """Render a URL to a PDF, handling markdown/text files, binary PDF
    attachments, and standard HTML web pages.

    ``walk_child_pages`` selects the load strategy for HTML pages (the page
    chrome is stripped in both modes):

    - ``True`` (docs walk): wait for the semantic main article container.
    - ``False`` (single page): wait for the page to settle without assuming a
      semantic main container.
    """
    parsed_path: str = urlparse(url).path
    filename: str = re.sub(r"[^a-zA-Z0-9_]", "_", parsed_path.strip("/")) or "index"
    output_path: Path = output_dir / f"{filename}.pdf"

    # 1. Inspect headers via lightweight HTTP HEAD
    content_type: str = ""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=10.0) as client:
            resp = await client.head(url)
            content_type = resp.headers.get("content-type", "").lower()
    except httpx.RequestError as exc:
        _LOG.debug("Header HEAD check failed for %s, proceeding to browser load: %s", url, exc)

    # 2. Direct-download handlers for non-HTML resources
    try:
        if _is_text_content(url, content_type):
            _LOG.info("Detected raw markdown/text endpoint: %s", url)
            raw_text: str = await _fetch_text(url)
            body_html: str = _render_body_html(raw_text, content_type, url)
            await page.set_content(_wrap_in_styled_page(body_html))
            await page.pdf(path=output_path, format="A4", margin=PDF_MARGIN)
            return output_path

        if _is_pdf_content(url, content_type):
            _LOG.info("Detected binary PDF attachment. Downloading directly: %s", url)
            await _download_pdf(url, output_path)
            return output_path
    except httpx.RequestError as exc:
        _LOG.warning("Direct download failed for %s, falling back to browser load: %s", url, exc)

    # 3. Standard HTML web pages
    try:
        _LOG.info("Printing: %s", url)

        await page.goto(url, wait_until="domcontentloaded", timeout=30000)

        if walk_child_pages:
            # Wait explicitly for main documentation article container to exist
            try:
                await page.wait_for_selector("main, article, [role='main']", timeout=10000)
            except PlaywrightTimeoutError:
                # Fallback if page doesn't use semantic main tags
                await page.wait_for_load_state("networkidle", timeout=10000)
        else:
            # Single-page capture: wait for the page to settle without assuming
            # a semantic main container. Tolerate pages that never reach
            # networkidle (long-polling, streaming, etc.).
            try:
                await page.wait_for_load_state("networkidle", timeout=10000)
            except PlaywrightTimeoutError:
                _LOG.debug("Page did not reach networkidle, proceeding anyway: %s", url)

        # Allow client-side rendering / web fonts to settle
        await page.wait_for_timeout(1500)

        # Strip page chrome (header/nav/footer/sidebar) in both modes
        await page.add_style_tag(content=SAFE_PRINT_CSS)

        # Generate PDF with layout background
        await page.pdf(
            path=output_path,
            format="A4",
            print_background=True,
            margin=PDF_MARGIN,
        )
        return output_path

    except PlaywrightError as exc:
        _LOG.warning("Failed to print %s: %s", url, exc)
        return None


# =====================================================================
# PHASE 3: NESTED MERGE & LINK REWRITING
# =====================================================================


def merge_tree_to_book(tree: dict[str, Any], output_filename: Path) -> bytes:
    """Merge per-page PDFs into a single book with a nested outline.

    External web links pointing at pages already inside the book are rewritten
    into internal PDF ``/GoTo`` destinations.
    """
    _LOG.info("Merging PDFs into structured book: %s", output_filename)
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
                    url_to_page_map[url] = current_page_idx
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

    # Post-process: Convert external Web URLs to internal PDF page jumps
    _LOG.info("Rewriting inline web links to internal PDF bookmarks...")
    reader = PdfReader(output_filename)
    writer = PdfWriter()

    for pdf_page in reader.pages:
        writer.add_page(pdf_page)

    for pdf_page in writer.pages:
        if "/Annots" in pdf_page:
            for annot_ref in pdf_page["/Annots"]:
                annot = annot_ref.get_object()
                if annot.get("/Subtype") == "/Link":
                    action = annot.get("/A")
                    if action and action.get("/S") == "/URI":
                        target_url: str = action.get("/URI", "").split("#")[0]
                        if target_url in url_to_page_map:
                            target_page_ref = writer.pages[
                                url_to_page_map[target_url]
                            ].indirect_reference

                            dest = ArrayObject([target_page_ref, NameObject("/Fit")])
                            goto_action = DictionaryObject(
                                {
                                    NameObject("/S"): NameObject("/GoTo"),
                                    NameObject("/D"): dest,
                                }
                            )
                            annot[NameObject("/A")] = goto_action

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
    """Scrape a URL and return PDF bytes.

    When ``walk_child_pages`` is True, linked documentation pages are
    discovered, each rendered to its own PDF inside the processing directory
    ``created_pdfs/``, and merged into a single book with a nested outline.

    When False, only the requested page is rendered (and saved under
    ``created_pdfs/``); its bytes are returned directly.
    """
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
            try:
                page = await browser.new_page()

                if not walk_child_pages:
                    pdf_path = await convert_url_to_pdf(
                        page, url, OUTPUT_DIR, walk_child_pages=False
                    )
                    if pdf_path is None:
                        raise HTTPException(
                            status_code=500,
                            detail=f"PDF generation failed for URL: {url}",
                        )
                    return await asyncio.to_thread(pdf_path.read_bytes)

                # PHASE 1: DISCOVER SITE TREE
                tree = await discover_universal_structure(page, url)

                # PHASE 2: PRINT PAGES TO PDF
                page_count: int = sum(
                    len(group["pages"]) for unit in tree["units"] for group in unit["groups"]
                )
                _LOG.info("Phase 2: converting %d documentation pages to PDF", page_count)
                for unit in tree["units"]:
                    for group in unit["groups"]:
                        for page_item in group["pages"]:
                            pdf_path = await convert_url_to_pdf(
                                page, page_item["url"], OUTPUT_DIR, walk_child_pages=True
                            )
                            if pdf_path:
                                page_item["pdf_path"] = str(pdf_path)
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
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"PDF generation failed: {exc}",
        ) from exc


# ── URL slug helper ────────────────────────────────────────────────────────────


def url_to_filename(url: str) -> str:
    """Derive a safe PDF filename from a URL.

    Strips scheme, query string, and fragment. Replaces non-alphanumeric
    characters with underscores, collapses consecutive underscores, and
    truncates the stem to 100 characters before appending ``.pdf``.

    Examples::
        https://example.com/path/to/page?q=1  →  example_com_path_to_page.pdf
        https://docs.python.org/3/library/re.html  →  docs_python_org_3_library_re.pdf
    """
    parsed = urlparse(url)
    # netloc + path, no scheme/query/fragment
    raw = f"{parsed.netloc}{parsed.path}"
    # Replace non-alphanumeric chars with _
    slug = re.sub(r"[^a-zA-Z0-9]", "_", raw)
    # Collapse consecutive underscores
    slug = re.sub(r"_+", "_", slug)
    # Strip leading/trailing underscores
    slug = slug.strip("_")
    # Truncate stem to 100 chars
    if len(slug) > 100:
        slug = slug[:100].rstrip("_")
    return f"{slug}.pdf" if slug else "document.pdf"


# ── Reachability check ─────────────────────────────────────────────────────────


async def check_url_reachable(url: str) -> None:
    """Verify the URL scheme is http/https and the host is reachable.

    Only blocks on network-level failures (DNS, TCP, timeout). HTTP status
    codes from the server (including redirects, auth walls, etc.) are NOT
    treated as errors — Playwright will handle the actual page load.

    Raises:
        HTTPException 400: if the scheme is not http/https.
        HTTPException 400: if a network-level error prevents reaching the host.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.",
        )

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as client:
            # We only care that the host is reachable — ignore any HTTP status.
            # Auth walls (302, 401, 403) are intentionally not blocked here;
            # Playwright will render whatever the server returns.
            await client.head(url)
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=400,
            detail="URL reachability check timed out. The host may be unreachable.",
        ) from None
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Could not reach URL: {exc}",
        ) from exc
