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
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

_LOG = logging.getLogger(__name__)

OUTPUT_DIR = Path("created_pdfs")

TREE_CACHE_FILE = OUTPUT_DIR / "universal_navigation_tree.json"

SAFE_PRINT_CSS = """
    /* 1. Hide site chrome, sidebars, forms, and UI icons */
    header, footer, nav, aside, 
    [class*="sidebar"i], [class*="navigation"i], [class*="drawer"i],
    [class*="newsletter"i], [class*="subscribe"i], [class*="share"i], [class*="related"i],
    button, form, iframe {
        display: none !important;
    }

    /* 2. Reset page bounds and outer container widths (do NOT destroy internal flex/grid layout on general divs!) */
    html, body {
        background: #ffffff !important;
        color: #111111 !important;
        font-size: 14px !important;
        line-height: 1.6 !important;
        margin: 0 !important;
        padding: 15px !important;
        width: 100% !important;
    }

    /* Target root containers only to un-restrict page width */
    main, article, section, body > div {
        max-width: 100% !important;
        width: auto !important;
        margin: 0 !important;
    }

    /* 3. Keep inline SVGs and icons inline */
    svg, img.icon, .icon svg, [class*="icon"i] {
        display: inline-block !important;
        vertical-align: middle !important;
        margin: 0 4px !important;
        max-width: 24px !important;
        max-height: 24px !important;
    }
    
    /* 4a. Container-level break prevention */
    figure, .image-wrapper {
        display: block !important;
        page-break-inside: avoid !important;
        break-inside: avoid !important;
        margin: 15px auto !important;
    }
    
    /* 4b. Standard article images & diagram dimensions */
    img:not([class*="icon"i]) {
        display: block !important;
        visibility: visible !important;
        opacity: 1 !important;
        max-width: 100% !important;
        
        /* Cap height to ~80% of A4 printable page */
        max-height: 230mm !important; 
        object-fit: contain !important;
        
        width: auto !important;
        height: auto !important;
        margin: 0 auto !important;
        
        page-break-inside: avoid !important;
        break-inside: avoid !important;
    }

    /* 5. Prevent unwanted breaks inside header card blocks */
    .header-content, [class*="header"i], [class*="meta"i], [class*="hero"i] {
        page-break-inside: avoid !important;
        break-inside: avoid !important;
    }

    /* 6. Fluid tables and code blocks */
    table {
        width: 100% !important;
        border-collapse: collapse !important;
        page-break-inside: auto !important;
    }

    tr {
        page-break-inside: avoid !important;
        page-break-after: auto !important;
    }

    pre, code {
        word-break: break-word !important;
        white-space: pre-wrap !important;
        max-width: 100% !important;
    }

    @page {
        margin: 15mm;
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


def _normalize_url(url: str, base_url: str | None = None) -> str:
    """Normalize a URL for deduplication and cross-referencing."""
    if base_url:
        url = urljoin(base_url, url)
    parsed = urlparse(url)
    path = parsed.path.removesuffix("/")
    if not parsed.netloc:
        return path
    return f"{parsed.scheme}://{parsed.netloc.lower()}{path}"


def _is_bad_href(href: str) -> bool:
    """Return True for hrefs that should never be navigated."""
    return not href or href.startswith(("#", "javascript:", "mailto:", "tel:"))


def _is_same_origin(url: str, base_url: str) -> bool:
    """Return True when ``url``'s host matches ``base_url``'s host."""
    return urlparse(url).netloc.lower() == urlparse(base_url).netloc.lower()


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
        r"""
        ({ baseHost }) => {
            const headerNav = document.querySelector('header, nav[aria-label*="main"i], nav[class*="top"i], [role="banner"]');
            if (!headerNav) return [];

            const EXCLUDE_REGEX = /log\s*in|sign\s*in|sign\s*up|console|dashboard|pricing|billing|settings|account|register|contact/i;
            const anchors = Array.from(headerNav.querySelectorAll('a[href]'));

            return anchors.map(a => {
                const href = a.getAttribute('href') || '';
                const title = a.innerText.trim();
                return { title, href };
            }).filter(item => {
                if (!item.title || !item.href) return false;
                if (EXCLUDE_REGEX.test(item.title) || EXCLUDE_REGEX.test(item.href)) return false;
                if (/^(javascript|mailto|tel):/i.test(item.href)) return false;
                if (item.href.startsWith('#')) return false;

                try {
                    const u = new URL(item.href, location.origin);
                    if (u.host !== baseHost) return false;
                } catch {
                    return false;
                }

                return true;
            });
        }
        """,
        {"baseHost": parsed_start.netloc},
    )

    if not top_tabs:
        top_tabs = [{"title": "Main Documentation", "href": start_url}]

    tree: dict[str, Any] = {"units": [], "start_url": start_url}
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

        sidebar_groups: list[dict[str, Any]] = await page.evaluate(
            r"""
            ({ baseHost }) => {
                const EXCLUDE_REGEX = /log\s*in|sign\s*in|sign\s*up|console|dashboard|pricing|billing|settings|account|register/i;
                const sidebar = document.querySelector('aside, nav[aria-label*="sidebar"i], nav[class*="sidebar"i], [class*="sidebar"i], [class*="drawer"i]');
                if (!sidebar) return [];

                const results = [];
                const headers = Array.from(sidebar.querySelectorAll('h2, h3, h4, h5, [class*="group"i] > *:first-child, [class*="header"i], [class*="title"i]'));

                if (headers.length > 0) {
                    for (let i = 0; i < headers.length; i++) {
                        const header = headers[i];
                        const title = header.innerText.trim();
                        if (!title || EXCLUDE_REGEX.test(title)) continue;

                        let container = header.parentElement;
                        const nextHeader = headers[i + 1] || null;
                        const candidates = [];
                        let el = header.nextElementSibling;
                        while (el && el !== nextHeader && !el.contains(nextHeader)) {
                            if (el.matches('ul, ol, div, section')) {
                                candidates.push(el);
                            }
                            el = el.nextElementSibling;
                        }
                        if (container) {
                            const childLists = Array.from(container.querySelectorAll('ul, ol'));
                            for (const list of childLists) {
                                if (!nextHeader || (!list.contains(nextHeader) && header.compareDocumentPosition(nextHeader) & Node.DOCUMENT_POSITION_FOLLOWING)) {
                                    if (list.compareDocumentPosition(header) & Node.DOCUMENT_POSITION_PRECEDING) {
                                        candidates.push(list);
                                    }
                                }
                            }
                        }

                        const seen = new Set();
                        const items = [];
                        for (const c of candidates) {
                            const links = Array.from(c.querySelectorAll('a[href]'));
                            for (const a of links) {
                                const href = a.getAttribute('href') || '';
                                if (/^(#|javascript:|mailto:|tel:)/.test(href)) continue;
                                const key = href + '|' + a.innerText.trim();
                                if (seen.has(key)) continue;
                                seen.add(key);
                                items.push({
                                    title: a.innerText.trim(),
                                    href: href
                                });
                            }
                        }

                        if (items.length > 0) {
                            results.push({ group_title: title, items });
                        }
                    }
                }

                if (results.length === 0) {
                    const allLinks = Array.from(sidebar.querySelectorAll('a[href]'));
                    results.push({
                        group_title: "General Topics",
                        items: allLinks.map(a => ({
                            title: a.innerText.trim(),
                            href: a.getAttribute('href') || ''
                        })).filter(i => i.title && i.href && !EXCLUDE_REGEX.test(i.title) && !EXCLUDE_REGEX.test(i.href) && !/^(#|javascript:|mailto:|tel:)/.test(i.href))
                    });
                }

                return results;
            }
            """,
            {"baseHost": parsed_start.netloc},
        )

        unit_entry: dict[str, Any] = {"unit_title": f"Unit: {tab_title}", "groups": []}

        tab_norm = _normalize_url(target_url)
        if _is_same_origin(target_url, base_domain) and tab_norm not in visited_urls:
            visited_urls.add(tab_norm)
            unit_entry["groups"].append(
                {
                    "group_title": tab_title or "Overview",
                    "pages": [{"title": tab_title or "Overview", "url": target_url}],
                }
            )

        for group in sidebar_groups:
            group_title: str = group["group_title"]
            group_pages: list[dict[str, str]] = []

            for item in group["items"]:
                href: str = item["href"]
                if _is_bad_href(href):
                    continue

                full_url: str = urljoin(base_domain, href).split("#")[0]
                norm_url = _normalize_url(full_url)

                if _is_same_origin(full_url, base_domain) and norm_url not in visited_urls:
                    visited_urls.add(norm_url)
                    group_pages.append({"title": item["title"], "url": full_url})

            if group_pages:
                unit_entry["groups"].append({"group_title": group_title, "pages": group_pages})

        if unit_entry["groups"]:
            tree["units"].append(unit_entry)

    await asyncio.to_thread(_write_tree_cache, tree)

    total_pages = sum(len(group["pages"]) for unit in tree["units"] for group in unit["groups"])
    _LOG.info("Discovery complete: mapped %d documentation pages", total_pages)

    if total_pages == 0:
        _LOG.warning("No documentation pages discovered; falling back to start URL only")
        tree["units"].append(
            {
                "unit_title": "Unit: Main Documentation",
                "groups": [
                    {
                        "group_title": "Overview",
                        "pages": [{"title": "Overview", "url": _normalize_url(start_url)}],
                    }
                ],
            }
        )

    return tree


# =====================================================================
# PHASE 2: CONVERT PAGES TO PDF
# =====================================================================


def _is_text_content(url: str, content_type: str) -> bool:
    return (
        "text/markdown" in content_type
        or "text/plain" in content_type
        or url.endswith((".md", ".txt"))
    )


def _is_pdf_content(url: str, content_type: str) -> bool:
    return "application/pdf" in content_type or url.endswith(".pdf")


async def _fetch_text(url: str) -> str:
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
        text_resp = await client.get(url)
        if text_resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"Text resource returned HTTP {text_resp.status_code}: {url}",
            )
        return text_resp.text


def _render_body_html(raw_text: str, content_type: str, url: str) -> str:
    if url.endswith(".md") or "markdown" in content_type:
        return markdown.markdown(raw_text, extensions=["fenced_code", "tables"])
    return (
        f"<pre style='white-space: pre-wrap; font-family: monospace;'>{html.escape(raw_text)}</pre>"
    )


def _wrap_in_styled_page(body_html: str) -> str:
    return STYLED_PAGE_TEMPLATE.format(body_html=body_html)


async def _download_pdf(url: str, output_path: Path) -> None:
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        pdf_resp = await client.get(url)
        if pdf_resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"PDF resource returned HTTP {pdf_resp.status_code}: {url}",
            )
        await asyncio.to_thread(output_path.write_bytes, pdf_resp.content)


async def convert_url_to_pdf(
    page: Page, url: str, output_dir: Path, walk_child_pages: bool
) -> Path | None:
    """Render a URL to a PDF, handling markdown/text files, binary PDF
    attachments, and standard HTML web pages.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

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
    except HTTPException:
        raise
    except httpx.RequestError as exc:
        _LOG.warning("Direct download failed for %s, falling back to browser load: %s", url, exc)

    # 3. Standard HTML web pages
    try:
        _LOG.info("Printing: %s", url)

        await page.goto(url, wait_until="domcontentloaded", timeout=15000)

        if walk_child_pages:
            try:
                await page.wait_for_selector("main, article, [role='main']", timeout=5000)
            except PlaywrightTimeoutError:
                pass
        else:
            try:
                await page.wait_for_load_state("networkidle", timeout=5000)
            except PlaywrightTimeoutError:
                _LOG.debug("Page did not reach networkidle, proceeding anyway: %s", url)

        await page.wait_for_timeout(500)

        # 🟢 CAP AUTO-SCROLL TO PREVENT INFINITE LOOPS (Max 10 steps / ~1s)
        await page.evaluate(r"""
            async () => {
                await new Promise((resolve) => {
                    let totalDistance = 0;
                    let count = 0;
                    const distance = 600;
                    const maxSteps = 10;
                    const timer = setInterval(() => {
                        const scrollHeight = document.body.scrollHeight;
                        window.scrollBy(0, distance);
                        totalDistance += distance;
                        count++;

                        if (totalDistance >= scrollHeight || count >= maxSteps) {
                            clearInterval(timer);
                            window.scrollTo(0, 0);
                            resolve();
                        }
                    }, 80);
                });
            }
        """)

        # 🟢 SAFETY RACE FOR IMAGE DECODING (Max 3s wait)
        await page.evaluate(r"""
            async () => {
                const mainContent = document.querySelector('main, article, [role="main"]') || document.body;
                const images = Array.from(mainContent.querySelectorAll('img'));
                const imgPromises = images.map(img => {
                    if (img.complete && img.naturalWidth !== 0) return Promise.resolve();
                    return new Promise(resolve => {
                        img.addEventListener('load', resolve, { once: true });
                        img.addEventListener('error', resolve, { once: true });
                    });
                });
                const timeout = new Promise(resolve => setTimeout(resolve, 3000));
                await Promise.race([Promise.all(imgPromises), timeout]);
            }
        """)

        # 🟢 EXPAND ACCORDION CARDS & DETAILS
        await page.evaluate(r"""
            () => {
                const mainContent = document.querySelector('main, article, [role="main"]') || document.body;
                mainContent.querySelectorAll('details').forEach(el => el.open = true);

                const toggles = Array.from(mainContent.querySelectorAll('[aria-expanded="false"]'));
                toggles.forEach(btn => {
                    const isNavToggle = btn.closest('header, nav, [role="navigation"], [class*="menu"i], [class*="drawer"i]');
                    const ariaLabel = (btn.getAttribute('aria-label') || '').toLowerCase();
                    const controls = (btn.getAttribute('aria-controls') || '').toLowerCase();

                    if (!isNavToggle && !ariaLabel.includes('menu') && !controls.includes('nav')) {
                        try { btn.click(); } catch (e) {}
                    }
                });
            }
        """)

        # 🟢 REMOVE LAYOUT SIDEBARS & ISOLATE MAIN CONTENT FLOW
        await page.evaluate(r"""
            () => {
                const article = document.querySelector('article, main, [role="main"]');
                if (article) {
                    // Remove inline max-width and grid/flex styles that lock width
                    article.removeAttribute('style');

                    // Un-hide details accordion tags
                    article.querySelectorAll('details').forEach(el => el.open = true);
                }
            }
        """)

        # 1. Un-lazy images and hydrate source attributes
        await page.evaluate(
            r"""
            async () => {
                const imgs = Array.from(document.querySelectorAll('img, picture source'));
                imgs.forEach(img => {
                    if (img.dataset.src) img.src = img.dataset.src;
                    if (img.dataset.srcset) img.srcset = img.dataset.srcset;
                    img.removeAttribute('loading');
                });

                // Wait for natural image loads
                await Promise.all(Array.from(document.images).map(img => {
                    if (img.complete) return Promise.resolve();
                    return new Promise(resolve => {
                        img.onload = resolve;
                        img.onerror = resolve;
                    });
                }));
            }
            """
        )

        # 2. Scroll to bottom and back to trigger observer scripts
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(500)
        await page.evaluate("window.scrollTo(0, 0)")
        await page.wait_for_timeout(300)

        # 3. Inject CSS and print PDF
        await page.add_style_tag(content=SAFE_PRINT_CSS)
        await page.pdf(
            path=output_path,
            format="A4",
            print_background=True,
            margin={"top": "0mm", "bottom": "0mm", "left": "0mm", "right": "0mm"},
        )


        # await page.pdf(
        #     path=output_path,
        #     format="A4",
        #     print_background=True,
        #     margin=PDF_MARGIN,
        # )
        return output_path

    except PlaywrightError as exc:
        _LOG.warning("Failed to print %s: %s", url, exc)
        return None


# =====================================================================
# PHASE 3: NESTED MERGE & LINK REWRITING
# =====================================================================


def merge_tree_to_book(tree: dict[str, Any], output_filename: Path) -> bytes:
    """Merge per-page PDFs into a single book with a nested outline."""
    _LOG.info("Merging PDFs into structured book: %s", output_filename)

    base_url: str = str(tree.get("start_url", "")) or ""

    total_pages = sum(len(group["pages"]) for unit in tree["units"] for group in unit["groups"])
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

    for pdf_page in reader.pages:
        writer.add_page(pdf_page)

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
    """Scrape a URL and return PDF bytes with parallelized page conversion."""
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

                # PHASE 2: PARALLEL PRINTING TO PDF
                all_page_items = [
                    page_item
                    for unit in tree["units"]
                    for group in unit["groups"]
                    for page_item in group["pages"]
                ]
                page_count = len(all_page_items)
                _LOG.info("Phase 2: converting %d documentation pages to PDF in parallel", page_count)

                # Concurrency lock (4 parallel pages)
                semaphore = asyncio.Semaphore(4)

                async def process_page(item: dict[str, Any]) -> bool:
                    async with semaphore:
                        context_page = await browser.new_page()
                        try:
                            pdf_path = await convert_url_to_pdf(
                                context_page, item["url"], OUTPUT_DIR, walk_child_pages=True
                            )
                            if pdf_path:
                                item["pdf_path"] = str(pdf_path)
                                return True
                            return False
                        finally:
                            await context_page.close()

                results = await asyncio.gather(*(process_page(item) for item in all_page_items))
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
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.",
        )

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as client:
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