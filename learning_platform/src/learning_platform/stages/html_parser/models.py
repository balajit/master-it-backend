"""Configuration and data transfer models for the HTML scraper stage."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class ScraperConfig(BaseModel):
    """Configuration options for the extraction and rendering pipeline."""

    viewport_width: int = 1280
    viewport_height: int = 900
    timeout_ms: int = 30000
    output_dir: Path = Field(default_factory=lambda: Path("./created_pdfs"))
    ignore_selectors: list[str] = Field(
        default_factory=lambda: [
            "header",
            "nav",
            "footer",
            "form",
            "button",
            "iframe",
            "aside",
            '[class*="sidebar"i]',
            '[class*="navigation"i]',
            '[class*="drawer"i]',
            '[class*="Newsletter"i]',
            '[class*="subscribe"i]',
            '[class*="share"i]',
            '[class*="recommend"i]',
        ]
    )


class ExtractedPageData(BaseModel):
    """Structured container holding extracted content."""

    url: str
    title: str = ""
    raw_article_html: str
    cleaned_document_html: str


class ProcessingResult(BaseModel):
    """Result holding output artifact paths."""

    target_url: str
    markdown_path: Path
    pdf_path: Path
