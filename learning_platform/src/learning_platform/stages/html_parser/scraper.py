# ruff: noqa: E501
"""Tree discovery, parallel processing coordinator, and public API interfaces."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from learning_platform.stages.html_parser.errors import HtmlScrapingError
from learning_platform.stages.html_parser.extractor import DocumentPipelineService
from learning_platform.stages.html_parser.models import ProcessingResult, ScraperConfig

_LOG = logging.getLogger(__name__)


def _normalize_url(url: str, base_url: str | None = None) -> str:
    if base_url:
        url = urljoin(base_url, url)
    parsed = urlparse(url)
    path = parsed.path.removesuffix("/")
    if not parsed.netloc:
        return path
    return f"{parsed.scheme}://{parsed.netloc.lower()}{path}"


def url_to_filename(url: str) -> str:
    parsed = urlparse(url)
    raw = f"{parsed.netloc}{parsed.path}"
    slug = re.sub(r"[^a-zA-Z0-9]", "_", raw)
    slug = re.sub(r"_+", "_", slug)
    slug = slug.strip("_")
    if len(slug) > 100:
        slug = slug[:100].rstrip("_")
    return slug if slug else "document"


async def discover_universal_structure(page: Page, start_url: str) -> dict[str, Any]:
    """Extract top header navigation tabs and sidebar hierarchy."""
    _LOG.info("Discovering navigation hierarchy from %s", start_url)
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

        try:
            await page.goto(target_url, wait_until="networkidle", timeout=20000)
        except PlaywrightError as exc:
            _LOG.warning("Skipping %s due to load issue: %s", tab_title, exc)
            continue

        sidebar_groups: list[dict[str, Any]] = await page.evaluate(
            r"""
            ({ baseHost }) => {
                const EXCLUDE_REGEX = /log\s*in|sign\s*in|sign\s*up|console|dashboard|pricing|billing|settings|account|register/i;
                const sidebar = document.querySelector(
                    'aside, nav[aria-label*="sidebar"i], nav[class*="sidebar"i], [class*="sidebar"i], [class*="drawer"i]');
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
                            if (el.matches('ul, ol, div, section')) candidates.push(el);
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
                                items.push({ title: a.innerText.trim(), href: href });
                            }
                        }

                        if (items.length > 0) results.push({ group_title: title, items });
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
            """,  # noqa: E501
            {"baseHost": parsed_start.netloc},
        )

        unit_entry: dict[str, Any] = {"unit_title": f"Unit: {tab_title}", "groups": []}
        tab_norm = _normalize_url(target_url)

        if tab_norm not in visited_urls:
            visited_urls.add(tab_norm)
            unit_entry["groups"].append(
                {
                    "group_title": tab_title or "Overview",
                    "pages": [{"title": tab_title or "Overview", "url": target_url}],
                }
            )

        for group in sidebar_groups:
            group_pages: list[dict[str, str]] = []

            for item in group["items"]:
                href: str = item["href"]
                full_url: str = urljoin(base_domain, href).split("#")[0]
                norm_url = _normalize_url(full_url)

                if norm_url not in visited_urls:
                    visited_urls.add(norm_url)
                    group_pages.append({"title": item["title"], "url": full_url})

            if group_pages:
                unit_entry["groups"].append(
                    {"group_title": group["group_title"], "pages": group_pages}
                )

        if unit_entry["groups"]:
            tree["units"].append(unit_entry)

    return tree


async def scrape_url_to_pdf_bytes(
    url: str, walk_child_pages: bool = True
) -> list[ProcessingResult]:
    """Discover documentation links, convert pages via Docling, and export PDFs."""
    config = ScraperConfig()
    service = DocumentPipelineService(config)
    results: list[ProcessingResult] = []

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
                    res = await service.render_and_export(page_data, context, url_to_filename(url))
                    return [res]

                # 1. Discover navigation tree
                discovery_page = await context.new_page()
                tree = await discover_universal_structure(discovery_page, url)
                await discovery_page.close()

                # 2. Extract discovered pages
                all_page_items = [
                    page_item
                    for unit in tree["units"]
                    for group in unit["groups"]
                    for page_item in group["pages"]
                ]

                _LOG.info(
                    "Processing %d discovered pages with Docling pipeline...",
                    len(all_page_items),
                )

                semaphore = asyncio.Semaphore(4)

                async def process_item(item: dict[str, Any]) -> ProcessingResult | None:
                    async with semaphore:
                        try:
                            item_url = item["url"]
                            page_data = await service.extract_page_data(item_url, context)
                            file_slug = url_to_filename(item_url)
                            return await service.render_and_export(page_data, context, file_slug)
                        except Exception as exc:
                            _LOG.warning("Failed processing page %s: %s", item["url"], exc)
                            return None

                task_results = await asyncio.gather(
                    *(process_item(item) for item in all_page_items)
                )
                results = [r for r in task_results if r is not None]

            finally:
                await browser.close()

        return results

    except PlaywrightTimeoutError as exc:
        raise HtmlScrapingError(f"Page load timed out for URL: {url}.", status_code=408) from exc
    except PlaywrightError as exc:
        raise HtmlScrapingError(f"Could not load page: {exc}", status_code=422) from exc
    except Exception as exc:
        raise HtmlScrapingError(f"Pipeline processing failed: {exc}", status_code=500) from exc


async def check_url_reachable(url: str) -> None:
    """Verify target host reachability."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HtmlScrapingError(
            f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.",
            status_code=400,
        )

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as client:
            await client.head(url)
    except httpx.TimeoutException as exc:
        raise HtmlScrapingError("URL reachability check timed out.", status_code=400) from exc
    except httpx.RequestError as exc:
        raise HtmlScrapingError(f"Could not reach URL: {exc}", status_code=400) from exc


if __name__ == "__main__":
    TEST_URL = "https://claude.com/blog/steering-claude-code-skills-hooks-rules-subagents-and-more"
    res = asyncio.run(scrape_url_to_pdf_bytes(TEST_URL, walk_child_pages=False))
    print(
        f"Generated {len(res)} output files. "
        f"PDF path: {res[0].pdf_path}, MD path: {res[0].markdown_path}"
    )
