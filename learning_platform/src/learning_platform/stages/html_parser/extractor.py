# ruff: noqa: E501
"""DOM extraction, HTML transformation, and Docling document conversion services."""

from __future__ import annotations

import asyncio
import logging

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PaginatedPipelineOptions
from docling.document_converter import DocumentConverter, HTMLFormatOption
from playwright.async_api import BrowserContext, Page

from learning_platform.stages.html_parser.models import (
    ExtractedPageData,
    ProcessingResult,
    ScraperConfig,
)

_LOG = logging.getLogger(__name__)


class PageExtractor:
    """Encapsulates Playwright DOM transformations, image hydration, and CSS styling."""

    def __init__(self, config: ScraperConfig):
        self.config = config

    async def hydrate_lazy_images(self, page: Page) -> None:
        """Triggers page scroll to hydrate lazy images/diagrams."""
        _LOG.info("Triggering page scroll for lazy images...")
        await page.evaluate(r"""
            async () => {
                await new Promise((resolve) => {
                    let totalHeight = 0;
                    const distance = 400;
                    const maxSteps = 15;
                    let step = 0;
                    const timer = setInterval(() => {
                        const scrollHeight = document.body.scrollHeight;
                        window.scrollBy(0, distance);
                        totalHeight += distance;
                        step++;
                        if (totalHeight >= scrollHeight || step >= maxSteps) {
                            clearInterval(timer);
                            window.scrollTo(0, 0);
                            resolve();
                        }
                    }, 80);
                });
            }
        """)
        await page.wait_for_timeout(1000)

    async def extract_clean_article(self, page: Page) -> str:
        """Evaluates DOM geometry and extracts cleaned article HTML."""
        _LOG.info("Extracting clean article content...")
        return await page.evaluate(
            r"""
            (ignoreSelectors) => {
                const article = document.querySelector('article, main, [role="main"]') || document.body;

                article.querySelectorAll('svg, img').forEach(el => {
                    const rect = el.getBoundingClientRect();
                    const width = Math.round(rect.width);
                    const height = Math.round(rect.height);
                    const parentTag = el.parentElement ? el.parentElement.tagName : '';
                    const isInlineText = ['P', 'SPAN', 'LI', 'A', 'H1', 'H2', 'H3', 'H4', 'TH', 'TD'].includes(parentTag);

                    if (width <= 48 && height <= 48) {
                        el.classList.add('doc-icon-small');
                        el.style.cssText = `width: ${width}px !important; height: ${height}px !important; display: inline-block !important;`;
                    } else if (isInlineText && width <= 100) {
                        el.classList.add('doc-icon-inline');
                    } else if (width > 48 && width <= 320) {
                        el.classList.add('doc-card-thumbnail');
                        el.style.cssText = `width: ${width}px !important; height: ${height > 0 ? height + 'px' : 'auto'} !important; max-width: 100% !important; object-fit: contain !important; display: block !important; margin: 10px auto !important;`;
                    } else {
                        el.classList.add('doc-hero-img');
                        const targetWidth = width > 0 ? Math.min(width, 680) : 680;
                        el.style.cssText = `width: 100% !important; max-width: ${targetWidth}px !important; height: auto !important; display: block !important; margin: 20px auto !important;`;
                    }
                });

                const clone = article.cloneNode(true);
                ignoreSelectors.forEach(sel => clone.querySelectorAll(sel).forEach(el => el.remove()));

                clone.querySelectorAll('img').forEach(img => {
                    if (img.dataset?.src) img.src = img.dataset.src;
                    if (img.dataset?.srcset) img.srcset = img.dataset.srcset;
                    img.removeAttribute('loading');
                });

                return clone.innerHTML;
            }
            """,
            self.config.ignore_selectors,
        )

    def wrap_in_document_template(self, article_html: str) -> str:
        """Wraps clean article HTML in print-optimized stylesheet."""
        return f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        @page {{ size: A4; margin: 18mm 15mm 18mm 15mm; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; font-size: 11pt; line-height: 1.6; color: #111; background: #fff; margin: 0; padding: 0; }}
        h1 {{ font-size: 22pt; margin-bottom: 12px; line-height: 1.25; }}
        h2 {{ font-size: 16pt; margin-top: 24px; margin-bottom: 10px; page-break-after: avoid; break-after: avoid; }}
        h3 {{ font-size: 13pt; margin-top: 18px; margin-bottom: 8px; page-break-after: avoid; break-after: avoid; }}
        table {{ width: 100% !important; border-collapse: collapse !important; margin: 20px 0 !important; display: table !important; }}
        tr {{ page-break-inside: avoid !important; break-inside: avoid !important; }}
        th, td {{ border: 1px solid #d1d5db !important; padding: 8px 10px !important; font-size: 9.5pt !important; vertical-align: top !important; }}
        th {{ background-color: #f3f4f6 !important; font-weight: 600 !important; }}
        .doc-icon-small {{ vertical-align: middle !important; object-fit: contain !important; margin: 0 4px !important; }}
        .doc-icon-inline {{ display: inline-block !important; vertical-align: -0.15em !important; width: auto !important; height: 1.1em !important; max-width: 24px !important; max-height: 24px !important; margin: 0 4px !important; }}
        .doc-card-thumbnail {{ object-fit: contain !important; page-break-inside: avoid !important; break-inside: avoid !important; }}
        .doc-hero-img {{ display: block !important; visibility: visible !important; opacity: 1 !important; max-width: 100% !important; max-height: 260mm !important; object-fit: contain !important; width: auto !important; height: auto !important; margin: 15px auto !important; page-break-inside: avoid !important; break-inside: avoid !important; }}
        div, p {{ orphans: 3; widows: 3; }}
    </style>
</head>
<body>
    <main>{article_html}</main>
</body>
</html>"""


class DocumentPipelineService:
    """Handles page extraction, Docling Markdown generation, and Playwright PDF export."""

    def __init__(self, config: ScraperConfig | None = None):
        self.config = config or ScraperConfig()
        self.extractor = PageExtractor(self.config)
        self.config.output_dir.mkdir(parents=True, exist_ok=True)

    async def extract_page_data(
        self, target_url: str, context: BrowserContext
    ) -> ExtractedPageData:
        """Navigates, hydrates, and extracts page content."""
        page = await context.new_page()
        try:
            _LOG.info(f"Navigating to {target_url}...")
            await page.goto(target_url, wait_until="networkidle", timeout=self.config.timeout_ms)

            title = await page.title()
            await self.extractor.hydrate_lazy_images(page)
            raw_article_html = await self.extractor.extract_clean_article(page)
            cleaned_doc_html = self.extractor.wrap_in_document_template(raw_article_html)

            return ExtractedPageData(
                url=target_url,
                title=title,
                raw_article_html=raw_article_html,
                cleaned_document_html=cleaned_doc_html,
            )
        finally:
            await page.close()

    async def render_and_export(
        self, page_data: ExtractedPageData, context: BrowserContext, file_prefix: str
    ) -> ProcessingResult:
        """Renders isolated clean HTML to generate Markdown via Docling and PDF via Playwright."""
        _LOG.info("Rendering clean isolated document...")
        clean_page = await context.new_page()
        try:
            await clean_page.set_content(page_data.cleaned_document_html, wait_until="networkidle")

            # 1. Export Markdown via Docling
            _LOG.info("Exporting Markdown via Docling...")
            pipeline_options = PaginatedPipelineOptions()
            converter = DocumentConverter(
                allowed_formats=[InputFormat.HTML],
                format_options={
                    InputFormat.HTML: HTMLFormatOption(pipeline_options=pipeline_options)
                },
            )
            docling_result = await asyncio.to_thread(
                converter.convert_string,
                content=page_data.cleaned_document_html,
                format=InputFormat.HTML,
            )

            md_out = self.config.output_dir / f"{file_prefix}.md"
            md_out.write_text(docling_result.document.export_to_markdown(), encoding="utf-8")

            # 2. Export PDF via Playwright
            _LOG.info("Exporting PDF...")
            pdf_out = self.config.output_dir / f"{file_prefix}.pdf"
            await clean_page.pdf(
                path=str(pdf_out),
                format="A4",
                print_background=True,
                margin={"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"},
            )

            _LOG.info("✅ Export successful: %s", pdf_out)
            return ProcessingResult(
                target_url=page_data.url,
                markdown_path=md_out,
                pdf_path=pdf_out,
            )
        finally:
            await clean_page.close()
