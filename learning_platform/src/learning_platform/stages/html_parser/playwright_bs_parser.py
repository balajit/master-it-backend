# ruff: noqa: E501
"""Scrape a web page into a CanonicalDocument via Docling HTML mapping.

Phase 2 entry point: this module bypasses the PDF translation by feeding
the rendered HTML straight into Docling and mapping its AST onto the
canonical ``DocumentNode`` model.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PaginatedPipelineOptions
from docling.document_converter import DocumentConverter, HTMLFormatOption
from docling_core.types.doc import (
    CodeItem,
    GroupItem,
    TableItem,
    TextItem,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

# Import your Canonical Document Schema
from learning_platform.models.document import (
    CanonicalDocument,
    CodeBlock,
    DocumentMetadata,
    DocumentNode,
    Heading,
    HeadingLevel,
    Paragraph,
    SourceLocation,
    StyledText,
    TableBlock,
    TableCell,
    TableRow,
    TextRun,
)

_LOG = logging.getLogger(__name__)

OUTPUT_DIR = Path("created_pdfs")
TREE_CACHE_FILE = OUTPUT_DIR / "universal_navigation_tree.json"
IMAGE_RESOLUTION_SCALE = 2.0
html_pipeline_options = PaginatedPipelineOptions()
html_pipeline_options.generate_page_images = True
html_pipeline_options.images_scale = IMAGE_RESOLUTION_SCALE


# Global Docling converter instance configured for HTML
_DOCLING_CONVERTER = DocumentConverter(
    allowed_formats=[InputFormat.HTML],
    format_options={InputFormat.HTML: HTMLFormatOption(pipeline_options=html_pipeline_options)},
)


# --- Helpers ---


def _write_tree_cache(tree: dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(TREE_CACHE_FILE, "w") as f:
        json.dump(tree, f, indent=2)


def _normalize_url(url: str, base_url: str | None = None) -> str:
    if base_url:
        url = urljoin(base_url, url)
    parsed = urlparse(url)
    path = parsed.path.removesuffix("/")
    if not parsed.netloc:
        return path
    return f"{parsed.scheme}://{parsed.netloc.lower()}{path}"


def _is_bad_href(href: str) -> bool:
    return not href or href.startswith(("#", "javascript:", "mailto:", "tel:"))


def _is_same_origin(url: str, base_url: str) -> bool:
    return urlparse(url).netloc.lower() == urlparse(base_url).netloc.lower()


# =====================================================================
# PHASE 1: UNIVERSAL TREE DISCOVERY
# =====================================================================


async def discover_universal_structure(page: Page, start_url: str) -> dict[str, Any]:
    """Extract top header navigation tabs and sidebar hierarchy."""
    _LOG.info("Phase 1: discovering navigation hierarchy from %s", start_url)
    await page.goto(start_url, wait_until="networkidle", timeout=30000)

    parsed_start = urlparse(start_url)
    base_domain = f"{parsed_start.scheme}://{parsed_start.netloc}"

    top_tabs: list[dict[str, str]] = await page.evaluate(
        r"""
        ({ baseHost }) => {
            const headerNav = document.querySelector('header, nav[aria-label*="main"i], nav[class*="top"i], [role="banner"]');
            if (!headerNav) return [];

            const EXCLUDE_REGEX = /log\s*in|sign\s*in|sign\s*up|console|dashboard|pricing|billing|settings|account|register|contact/i;
            const anchors = Array.from(headerNav.querySelectorAll('a[href]'));

            return anchors.map(a => ({
                title: a.innerText.trim(),
                href: a.getAttribute('href') || ''
            })).filter(item => {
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
                                items.push({ title: a.innerText.trim(), href });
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
    return tree


# =====================================================================
# DOCLING AST TO CANONICAL NODE MAPPER
# =====================================================================


def convert_docling_to_nodes(html_content: str, url: str) -> list[DocumentNode]:
    """Parses rendered HTML string using Docling and maps AST nodes to DocumentNodes."""

    # 1. Parse string using Docling
    result = _DOCLING_CONVERTER.convert_string(content=html_content, format=InputFormat.HTML)
    doc = result.document

    # 2. Page Root Container Node
    page_root = DocumentNode(
        id=uuid.uuid4(),
        parent_id=None,
        content=Paragraph(
            type="paragraph", text=StyledText(runs=[TextRun(text=f"Page Root: {url}")])
        ),
        level=0,
        source=SourceLocation(file=url),
    )

    docling_to_node_id: dict[int, uuid.UUID] = {}
    all_nodes: list[DocumentNode] = [page_root]
    seq_counter = 1

    heading_map = {
        "section_header": HeadingLevel.SECTION,
        "title": HeadingLevel.CHAPTER,
        "subtitle": HeadingLevel.SUBSECTION,
    }

    # 3. Iterate through Docling's AST items
    for item, _level in doc.iterate_items():
        if isinstance(item, GroupItem):
            continue

        item_id = id(item)
        node_content = None
        node_level = 0

        # Determine parent ID using Docling's parent pointer
        parent_id = page_root.id
        if hasattr(item, "parent") and item.parent and id(item.parent) in docling_to_node_id:
            parent_id = docling_to_node_id[id(item.parent)]

        # Headings
        if hasattr(item, "label") and item.label in ["title", "section_header", "subtitle"]:
            node_level = heading_map.get(item.label, HeadingLevel.SECTION)
            text_str = getattr(item, "text", "")
            node_content = Heading(
                type="heading",
                level=node_level,
                text=StyledText(runs=[TextRun(text=text_str)]),
            )

        # Paragraphs / Text
        elif isinstance(item, TextItem):
            text_str = item.text.strip()
            if not text_str:
                continue
            node_content = Paragraph(
                type="paragraph",
                text=StyledText(runs=[TextRun(text=text_str)]),
            )

        # Code Blocks
        elif isinstance(item, CodeItem):
            code_text = getattr(item, "text", "")
            lang = getattr(item, "code_language", "") or ""
            node_content = CodeBlock(type="code_block", code=code_text, language=lang)

        # Tables
        elif isinstance(item, TableItem):
            rows = []
            headers = []

            # Map Docling Table data directly
            if hasattr(item, "data") and item.data:
                for row_idx, row in enumerate(item.data.table_cells):
                    cells = []
                    is_header_row = row_idx == 0
                    for cell in row:
                        cell_text = cell.text or ""
                        if is_header_row:
                            headers.append(cell_text)
                        cells.append(
                            TableCell(
                                content=[TextRun(text=cell_text)],
                                header=is_header_row,
                                row_span=getattr(cell, "row_span", 1),
                                col_span=getattr(cell, "col_span", 1),
                            )
                        )
                    if cells:
                        rows.append(TableRow(cells=cells, is_header=is_header_row))

            node_content = TableBlock(type="table", rows=rows, headers=headers)

        if node_content:
            new_node = DocumentNode(
                id=uuid.uuid4(),
                parent_id=parent_id,
                content=node_content,
                level=node_level,
                seq=seq_counter,
                source=SourceLocation(
                    file=url, element_ref=getattr(item, "label", "docling_node")
                ),
            )
            seq_counter += 1
            docling_to_node_id[item_id] = new_node.id
            all_nodes.append(new_node)

    return all_nodes


# =====================================================================
# PLAYWRIGHT HYDRATOR
# =====================================================================


async def scrape_page_to_nodes(page: Page, url: str) -> list[DocumentNode]:
    """Navigates, hydrates interactive DOM components, and passes rendered HTML to Docling."""
    _LOG.info("Scraping canonical nodes from: %s", url)
    await page.goto(url, wait_until="domcontentloaded", timeout=15000)

    with contextlib.suppress(PlaywrightTimeoutError):
        await page.wait_for_selector("main, article, [role='main']", timeout=5000)

    # Hydrate interactive accordions and un-lazy images
    await page.evaluate(r"""
                        async () => {
                            const mainContent = document.querySelector('main, article, [role="main"]') || document.body;
                            mainContent.querySelectorAll('details').forEach(el => el.open = true);

                            const imgs = Array.from(mainContent.querySelectorAll('img, picture source'));
                            imgs.forEach(img => {
                                if (img.dataset.src) img.src = img.dataset.src;
                                if (img.dataset.srcset) img.srcset = img.dataset.srcset;
                                img.removeAttribute('loading');
                            });
                        }
                        """)

    html_content = await page.content()
    # Execute Docling conversion in an executor thread so it doesn't block asyncio event loop
    return await asyncio.to_thread(convert_docling_to_nodes, html_content, url)


# =====================================================================
# MAIN PIPELINE
# =====================================================================


async def scrape_url_to_canonical_document(
    url: str, walk_child_pages: bool = True
) -> CanonicalDocument:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
        try:
            page = await browser.new_page()

            if not walk_child_pages:
                nodes = await scrape_page_to_nodes(page, url)
                doc = CanonicalDocument(
                    source=url,
                    title=urlparse(url).path or "Document",
                    nodes=nodes,
                )
                doc.rebuild_index()
                return doc

            # Phase 1: Site Tree Discovery
            tree = await discover_universal_structure(page, url)

            all_page_items = [
                page_item
                for unit in tree["units"]
                for group in unit["groups"]
                for page_item in group["pages"]
            ]

            # Phase 2: Parallel Node Extraction
            semaphore = asyncio.Semaphore(4)

            async def process_item(item: dict[str, Any]) -> list[DocumentNode]:
                async with semaphore:
                    ctx_page = await browser.new_page()
                    try:
                        return await scrape_page_to_nodes(ctx_page, item["url"])
                    except Exception as e:
                        _LOG.warning("Failed to extract nodes from %s: %s", item["url"], e)
                        return []
                    finally:
                        await ctx_page.close()

            extracted_results = await asyncio.gather(
                *(process_item(item) for item in all_page_items)
            )

            # Phase 3: Construct Unified Canonical Document Tree
            doc_root_id = uuid.uuid4()
            site_title = urlparse(url).netloc

            root_node = DocumentNode(
                id=doc_root_id,
                parent_id=None,
                content=Paragraph(
                    type="paragraph",
                    text=StyledText(runs=[TextRun(text=f"Documentation Root for {site_title}")]),
                ),
                page=1,
            )

            all_nodes: list[DocumentNode] = [root_node]

            # Merge page trees into master tree
            for page_nodes in extracted_results:
                if not page_nodes:
                    continue

                page_root = page_nodes[0]
                page_root.parent_id = doc_root_id
                root_node.children.append(page_root)

                all_nodes.extend(page_nodes)

            canonical_doc = CanonicalDocument(
                source=url,
                title=site_title,
                metadata=DocumentMetadata(title=site_title, file_type="web_scrape"),
                nodes=all_nodes,
            )

            canonical_doc.rebuild_index()
            return canonical_doc

        finally:
            await browser.close()
