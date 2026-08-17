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
from typing import Any, Optional, List
from urllib.parse import urljoin, urlparse

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PaginatedPipelineOptions
from docling.document_converter import DocumentConverter, HTMLFormatOption
from docling_core.types.doc import (
    CodeItem,
    GroupItem,
    TableItem,
    TextItem,
    PictureItem,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from learning_platform.models.document import DocumentEnvelope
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
    TableOfContents,
    TableOfContentsEntry,
    TableOfContentsType,
    TextRun,
    InlineStyle,
    FontInfo,
    NoteType,
    Note,
    ContentBlock,
    ListItem,
    ListStyle,
    ListBlock,
    Figure,
    Link,
)
from learning_platform.stages.html_parser import ScraperConfig
from learning_platform.stages.html_parser.document_partition import DocumentTreePartitioner
from learning_platform.stages.html_parser.extractor import PageExtractor
from learning_platform.stages.html_parser.partitioning_strategy import PartitionConfig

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
def _source_doc_id(source: str) -> uuid.UUID:
    """Return a deterministic document ID derived from the source URL."""
    from learning_platform.service import stable_doc_id  # noqa: TID251

    return uuid.UUID(stable_doc_id(source)[:32])


def create_toc_node(entries: list[TableOfContentsEntry], parent_id: uuid.UUID | None = None) -> DocumentNode:
    """Helper to build a canonical TableOfContents node."""
    return DocumentNode(
        id=uuid.uuid4(),
        parent_id=parent_id,
        content=TableOfContents(
            type="table_of_contents",
            toc_type=TableOfContentsType.AUTO,
            entries=entries,
        ),
        seq=0,
    )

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
# INLINE TEXT & ANNOTATION PARSER HELPERS
# =====================================================================


def _build_styled_text(docling_item: Any) -> StyledText:
    """Extracts inline formatting annotations (bold, italic, links) from Docling items."""
    text_str = getattr(docling_item, "text", "") or ""
    text_str = text_str.strip()

    if not text_str:
        return StyledText(runs=[])

    runs: list[TextRun] = []

    # Check for Docling inline text annotations
    annotations = getattr(docling_item, "annotations", []) or []

    if not annotations:
        # Simple plain text run
        return StyledText(runs=[TextRun(text=text_str)])

    # Process annotations if available (e.g. inline links, bold, code)
    for ann in annotations:
        ann_type = getattr(ann, "kind", "") or getattr(ann, "type", "")
        ann_text = getattr(ann, "text", text_str)

        style = InlineStyle()
        link_target = ""

        if ann_type in ["bold", "strong"]:
            style.font = FontInfo(is_bold=True)
        elif ann_type in ["italic", "em"]:
            style.font = FontInfo(is_italic=True)
        elif ann_type in ["code", "monospace"]:
            style.font = FontInfo(name="monospace")
        elif ann_type in ["link", "url"]:
            link_target = getattr(ann, "url", "") or getattr(ann, "href", "")

        runs.append(TextRun(text=ann_text, style=style, link_target=link_target))

    if not runs:
        runs = [TextRun(text=text_str)]

    return StyledText(runs=runs)


# =====================================================================
# DOCLING AST TO CANONICAL NODE MAPPER
# =====================================================================

def convert_docling_to_nodes(html_content: str, url: str) -> list[DocumentNode]:
    """Parses rendered HTML string using Docling and maps AST hierarchy to DocumentNodes."""

    result = _DOCLING_CONVERTER.convert_string(content=html_content, format=InputFormat.HTML)
    doc = result.document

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

    for item, _level in doc.iterate_items():
        item_id = id(item)

        # 1. Parent resolution
        parent_id = page_root.id
        if hasattr(item, "parent") and item.parent:
            parent_item_id = id(item.parent)
            if parent_item_id in docling_to_node_id:
                parent_id = docling_to_node_id[parent_item_id]

        # 2. Structural Containers (GroupItem)
        if isinstance(item, GroupItem):
            group_label = getattr(item, "label", "").lower()

            # Handle Admonitions / Callouts (e.g. note boxes)
            if "note" in group_label or "warning" in group_label or "tip" in group_label:
                note_kind = NoteType.WARNING if "warning" in group_label else NoteType.INFO
                group_node = DocumentNode(
                    id=uuid.uuid4(),
                    parent_id=parent_id,
                    content=Note(type="note", note_type=note_kind, text=StyledText()),
                    seq=seq_counter,
                    source=SourceLocation(file=url, element_ref=group_label),
                )
                seq_counter += 1
                docling_to_node_id[item_id] = group_node.id
                all_nodes.append(group_node)
            else:
                # Transparent container mapping: map group item ID directly to nearest parent
                docling_to_node_id[item_id] = parent_id

            continue

        node_content: ContentBlock | None = None
        node_level = 0

        # 3. Headings
        if hasattr(item, "label") and item.label in ["title", "section_header", "subtitle"]:
            node_level = heading_map.get(item.label, HeadingLevel.SECTION)
            styled_txt = _build_styled_text(item)
            node_content = Heading(
                type="heading",
                level=node_level,
                text=styled_txt,
            )

        # 4. List Items
        elif isinstance(item, ListItem):
            styled_txt = _build_styled_text(item)
            is_numbered = getattr(item, "is_ordered", False)
            list_style = ListStyle.NUMBERED if is_numbered else ListStyle.BULLET

            node_content = ListBlock(
                type="list",
                style=list_style,
                items=[ListItem(text=styled_txt)],
            )

        # 5. Figures & Pictures
        elif isinstance(item, PictureItem):
            img_uri = ""
            if hasattr(item, "image") and item.image and hasattr(item.image, "uri"):
                img_uri = str(item.image.uri)
            elif hasattr(item, "uri"):
                img_uri = getattr(item, "uri", "")

            caption_txt = getattr(item, "caption", "") or getattr(item, "text", "") or ""

            node_content = Figure(
                type="figure",
                image_uri=img_uri,
                caption_text=caption_txt,
                alt_text=caption_txt,
            )

        # 6. Paragraphs & Generic Text / Links
        elif isinstance(item, TextItem):
            text_str = item.text.strip()
            if not text_str:
                continue

            styled_txt = _build_styled_text(item)

            # Separate standalone links into Link blocks if applicable
            if len(styled_txt.runs) == 1 and styled_txt.runs[0].link_target:
                node_content = Link(
                    type="link",
                    link_type="external",
                    text=styled_txt,
                    url=styled_txt.runs[0].link_target,
                )
            else:
                node_content = Paragraph(
                    type="paragraph",
                    text=styled_txt,
                )

        # 7. Code Blocks
        elif isinstance(item, CodeItem):
            code_text = getattr(item, "text", "")
            lang = getattr(item, "code_language", "") or ""
            node_content = CodeBlock(type="code_block", code=code_text, language=lang)

        # 8. Tables
        elif isinstance(item, TableItem):
            rows = []
            headers = []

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

            caption = getattr(item, "caption", "") or ""
            node_content = TableBlock(
                type="table", rows=rows, headers=headers, caption=caption
            )

        # Register non-container node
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
# SCRAPER INTEGRATION
# =====================================================================


async def scrape_page_to_nodes(page: Page, url: str) -> list[DocumentNode]:
    """Navigates, runs DOM transformations, and passes cleaned HTML to Docling."""
    _LOG.info("Scraping canonical nodes from: %s", url)

    config = ScraperConfig()
    extractor = PageExtractor(config)

    await page.goto(url, wait_until="networkidle", timeout=config.timeout_ms)

    await extractor.hydrate_lazy_images(page)
    raw_article = await extractor.extract_clean_article(page)
    cleaned_html = extractor.wrap_in_document_template(raw_article)

    return await asyncio.to_thread(convert_docling_to_nodes, cleaned_html, url)

def convert_docling_to_nodes_old(html_content: str, url: str) -> list[DocumentNode]:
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


async def scrape_page_to_nodes_old(page: Page, url: str) -> list[DocumentNode]:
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
    url: str,
    walk_child_pages: bool = False,
    partition_config: Optional[PartitionConfig] = None,
) -> DocumentEnvelope:
    """
    Scrapes a URL and partitions the extracted hierarchy into a generalized DocumentEnvelope.
    """
    partition_config = partition_config or PartitionConfig()
    partitioner = DocumentTreePartitioner(partition_config)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
        try:
            page = await browser.new_page()
            site_title = urlparse(url).netloc or "Documentation"

            # ---------------------------------------------------------
            # 1. Single Page Mode (Backward Compatibility)
            # ---------------------------------------------------------
            if not walk_child_pages:
                nodes = await scrape_page_to_nodes(page, url)
                _LOG.debug("Single-page scrape: %s nodes=%d", url, len(nodes))
                if nodes:
                    page_root = nodes[0]
                    single_toc = create_toc_node(
                        entries=[
                            TableOfContentsEntry(
                                label=site_title,
                                page_number=1,
                                node_id=page_root.id,
                                indent_level=0,
                            )
                        ],
                        parent_id=page_root.id,
                    )
                    nodes.insert(1, single_toc)

                doc = CanonicalDocument(
                    id=_source_doc_id(url),
                    source=url,
                    title=site_title,
                    metadata=DocumentMetadata(title=site_title, file_type="web_scrape"),
                    nodes=nodes,
                )
                doc.rebuild_index()

                _LOG.debug(
                    "Single-page parse complete: source=%s nodes=%d",
                    url,
                    len(doc.nodes),
                )

                return DocumentEnvelope(
                    envelope_id=uuid.uuid4(),
                    source_url_or_path=url,
                    documents=[doc],
                )

            # ---------------------------------------------------------
            # 2. Universal Navigation Discovery
            # ---------------------------------------------------------
            tree = await discover_universal_structure(page, url)
            _LOG.debug("Navigation discovery complete for %s", url)

            # ---------------------------------------------------------
            # 3. Resolve Book Specifications via Partition Strategy
            # ---------------------------------------------------------
            partition_specs = partitioner.partition_tree(tree, site_title)
            _LOG.debug(
                "Partitioning complete: %d spec(s) for %s",
                len(partition_specs),
                url,
            )

            # ---------------------------------------------------------
            # 4. Scrape & Build Canonical Documents
            # ---------------------------------------------------------
            semaphore = asyncio.Semaphore(4)

            async def scrape_single_item(item_url: str) -> List[DocumentNode]:
                async with semaphore:
                    ctx_page = await browser.new_page()
                    try:
                        return await scrape_page_to_nodes(ctx_page, item_url)
                    except Exception as e:
                        _LOG.warning("Failed to extract nodes from %s: %s", item_url, e)
                        return []
                    finally:
                        await ctx_page.close()

            canonical_documents: List[CanonicalDocument] = []

            for spec in partition_specs:
                book_root_id = uuid.uuid4()
                book_root = DocumentNode(
                    id=book_root_id,
                    parent_id=None,
                    content=Paragraph(
                        type="paragraph",
                        text=StyledText(runs=[TextRun(text=f"Book Root: {spec.title}")]),
                    ),
                    level=0,
                    page=1,
                )

                book_nodes: List[DocumentNode] = [book_root]
                group_toc_entries: List[TableOfContentsEntry] = []

                # Determine the primary source URL for this specific book
                # Falls back to root entry URL if spec.pages happens to be empty
                book_source_url = spec.pages[0]["url"] if spec.pages else url

                # Scrape pages in spec concurrently
                page_tasks = [scrape_single_item(pg["url"]) for pg in spec.pages]
                extracted_pages = await asyncio.gather(*page_tasks)
                _LOG.debug(
                    "Scraped spec '%s': %d page(s)",
                    spec.title,
                    len(extracted_pages),
                )

                for pg_info, page_nodes in zip(spec.pages, extracted_pages):
                    if not page_nodes:
                        continue

                    pg_title = pg_info.get("title", "Page")
                    page_root = page_nodes[0]
                    page_root.parent_id = book_root_id

                    group_toc_entries.append(
                        TableOfContentsEntry(
                            label=pg_title,
                            node_id=page_root.id,
                            indent_level=0,
                        )
                    )
                    book_nodes.extend(page_nodes)

                if group_toc_entries:
                    group_toc_node = create_toc_node(group_toc_entries, parent_id=book_root_id)
                    book_nodes.insert(1, group_toc_node)

                # Post-Processing: Node Threshold Slice Guard
                # If a spec produced too many nodes (e.g., > 500), chunk into sub-documents
                if len(book_nodes) > partition_config.max_nodes_per_book:
                    _LOG.info("Book '%s' exceeded max node threshold (%d nodes). Splitting...", spec.title, len(book_nodes))
                    # Optionally split here or tag metadata for downstream processing

                doc = CanonicalDocument(
                    id=_source_doc_id(book_source_url),
                    source=book_source_url,
                    title=spec.title,
                    metadata=DocumentMetadata(
                        title=spec.title,
                        file_type="web_scrape",
                        extra={"unit": spec.unit_title, "group": spec.group_title, "root_entry_url": url},
                    ),
                    nodes=book_nodes,
                )
                doc.rebuild_index()
                canonical_documents.append(doc)
                _LOG.debug(
                    "Built canonical document '%s' nodes=%d source=%s",
                    spec.title,
                    len(book_nodes),
                    book_source_url,
                )

            # Package into Document Envelope
            return DocumentEnvelope(
                envelope_id=uuid.uuid4(),
                source_url_or_path=url,
                documents=canonical_documents,
            )

        finally:
            await browser.close()

async def scrape_url_to_canonical_document_old(
    url: str, walk_child_pages: bool = True
) -> CanonicalDocument:
    """Scrapes a URL into a unified CanonicalDocument with multi-level TOC generation."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
        try:
            page = await browser.new_page()
            site_title = urlparse(url).netloc or "Documentation"

            # ---------------------------------------------------------
            # CASE 1: Single Page Mode (No Child Walking)
            # ---------------------------------------------------------
            if not walk_child_pages:
                nodes = await scrape_page_to_nodes(page, url)

                # Insert Single-Entry TOC at top of page root
                if nodes:
                    page_root = nodes[0]
                    single_toc = create_toc_node(
                        entries=[
                            TableOfContentsEntry(
                                label=site_title,
                                page_number=1,
                                node_id=page_root.id,
                                indent_level=0,
                            )
                        ],
                        parent_id=page_root.id,
                    )
                    # Insert TOC right after page root
                    nodes.insert(1, single_toc)

                doc = CanonicalDocument(
                    source=url,
                    title=site_title,
                    metadata=DocumentMetadata(title=site_title, file_type="web_scrape"),
                    nodes=nodes,
                )
                doc.rebuild_index()
                return doc

            # ---------------------------------------------------------
            # PHASE 1: Discover Navigation Hierarchy Tree
            # ---------------------------------------------------------
            tree = await discover_universal_structure(page, url)

            # Master Root Node for the entire canonical document
            doc_root_id = uuid.uuid4()
            root_node = DocumentNode(
                id=doc_root_id,
                parent_id=None,
                content=Paragraph(
                    type="paragraph",
                    text=StyledText(runs=[TextRun(text=f"Documentation Root: {site_title}")]),
                ),
                level=0,
                page=1,
            )

            all_canonical_nodes: list[DocumentNode] = [root_node]
            master_toc_entries: list[TableOfContentsEntry] = []

            # ---------------------------------------------------------
            # PHASE 2 & 3: Crawl Child Pages & Build Group Hierarchy
            # ---------------------------------------------------------
            semaphore = asyncio.Semaphore(4)

            async def scrape_single_item(item_url: str) -> list[DocumentNode]:
                async with semaphore:
                    ctx_page = await browser.new_page()
                    try:
                        return await scrape_page_to_nodes(ctx_page, item_url)
                    except Exception as e:
                        _LOG.warning("Failed to extract nodes from %s: %s", item_url, e)
                        return []
                    finally:
                        await ctx_page.close()

            # Iterate through discovered Units and Groups
            for unit in tree.get("units", []):
                unit_title = unit.get("unit_title", "Unit")

                # Master TOC Unit Header
                master_toc_entries.append(TableOfContentsEntry(label=unit_title, indent_level=0))

                for group in unit.get("groups", []):
                    group_title = group.get("group_title", "Group")

                    # Create a Structural Group Container Node
                    group_node_id = uuid.uuid4()
                    group_node = DocumentNode(
                        id=group_node_id,
                        parent_id=doc_root_id,
                        content=Paragraph(
                            type="paragraph",
                            text=StyledText(runs=[TextRun(text=f"Group: {group_title}")]),
                        ),
                        level=1,
                    )
                    all_canonical_nodes.append(group_node)

                    # Master TOC Group Header
                    master_toc_entries.append(
                        TableOfContentsEntry(label=group_title, indent_level=1)
                    )

                    group_pages = group.get("pages", [])
                    group_toc_entries: list[TableOfContentsEntry] = []

                    # Scrape all child pages in this group concurrently
                    page_tasks = [scrape_single_item(pg["url"]) for pg in group_pages]
                    extracted_pages = await asyncio.gather(*page_tasks)

                    # Attach extracted page trees to group node
                    for pg_info, page_nodes in zip(group_pages, extracted_pages):
                        if not page_nodes:
                            continue

                        pg_title = pg_info.get("title", "Page")
                        page_root = page_nodes[0]
                        page_root.parent_id = group_node_id

                        # Track TOC entries for both Group TOC and Master TOC
                        entry = TableOfContentsEntry(
                            label=pg_title,
                            node_id=page_root.id,
                            indent_level=2,
                        )
                        group_toc_entries.append(
                            TableOfContentsEntry(
                                label=pg_title, node_id=page_root.id, indent_level=0
                            )
                        )
                        master_toc_entries.append(entry)

                        all_canonical_nodes.extend(page_nodes)

                    # Insert Per-Group TOC at start of group node
                    if group_toc_entries:
                        group_toc_node = create_toc_node(
                            group_toc_entries, parent_id=group_node_id
                        )
                        all_canonical_nodes.append(group_toc_node)

            # ---------------------------------------------------------
            # CASE 2 & 3 MASTER TOC INJECTION
            # ---------------------------------------------------------
            if master_toc_entries:
                master_toc_node = create_toc_node(master_toc_entries, parent_id=doc_root_id)
                # Insert master TOC right below the main document root
                all_canonical_nodes.insert(1, master_toc_node)

            # Reconstruct tree and build node lookup index
            canonical_doc = CanonicalDocument(
                source=url,
                title=site_title,
                metadata=DocumentMetadata(title=site_title, file_type="web_scrape"),
                nodes=all_canonical_nodes,
            )

            canonical_doc.rebuild_index()
            return canonical_doc

        finally:
            await browser.close()
