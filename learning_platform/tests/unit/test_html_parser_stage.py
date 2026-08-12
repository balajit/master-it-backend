"""Unit tests for the HTML scraper stage adapter and helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from learning_platform.stages.html_parser.errors import HtmlScrapingError
from learning_platform.stages.html_parser.models import (
    ProcessingResult,
    ScraperConfig,
)
from learning_platform.stages.html_parser.scraper import (
    check_url_reachable,
    url_to_filename,
)
from learning_platform.stages.html_parser.stage import UrlPdfScraperStage


# ── url_to_filename ──────────────────────────────────────────────────────────


def test_url_to_filename_slugs_host_and_path() -> None:
    slug = url_to_filename("https://docs.example.com/guide/installation")
    assert slug == "docs_example_com_guide_installation"


def test_url_to_filename_collapses_duplicate_separators() -> None:
    slug = url_to_filename("https://example.com//path//to//page")
    assert "path_to_page" in slug


def test_url_to_filename_falls_back_for_bare_urls() -> None:
    assert url_to_filename("https://example.com") == "example_com"


# ── UrlPdfScraperStage ───────────────────────────────────────────────────────


class _FakeResult:
    def __init__(self, pdf_path: Path) -> None:
        self.pdf_path = pdf_path


def test_stage_creates_output_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output_dir = tmp_path / "created_pdfs"
    config = ScraperConfig(output_dir=output_dir)
    stage = UrlPdfScraperStage(config)
    assert output_dir.is_dir()
    assert stage._config is config


def test_scrape_to_pdf_returns_first_pdf_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pdf = tmp_path / "out.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(
        "learning_platform.stages.html_parser.stage.scrape_url_to_pdf_bytes",
        _make_async_scraper([_FakeResult(pdf)]),
    )
    stage = UrlPdfScraperStage(ScraperConfig(output_dir=tmp_path / "out"))

    assert stage.scrape_to_pdf("https://docs.example.com/guide") == str(pdf)


def test_scrape_to_pdf_raises_when_no_results(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "learning_platform.stages.html_parser.stage.scrape_url_to_pdf_bytes",
        _make_async_scraper([]),
    )
    stage = UrlPdfScraperStage(ScraperConfig(output_dir=tmp_path / "out"))

    with pytest.raises(HtmlScrapingError, match="No PDF generated"):
        stage.scrape_to_pdf("https://docs.example.com/guide")


def test_scrape_to_pdf_raises_when_scraper_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def failing_scraper(url: str, walk_child_pages: bool) -> list[Any]:
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "learning_platform.stages.html_parser.stage.scrape_url_to_pdf_bytes",
        failing_scraper,
    )
    stage = UrlPdfScraperStage(ScraperConfig(output_dir=tmp_path / "out"))

    with pytest.raises(HtmlScrapingError, match="Failed to scrape"):
        stage.scrape_to_pdf("https://docs.example.com/guide")


def test_scrape_to_pdf_raises_when_pdf_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "learning_platform.stages.html_parser.stage.scrape_url_to_pdf_bytes",
        _make_async_scraper([_FakeResult(tmp_path / "missing.pdf")]),
    )
    stage = UrlPdfScraperStage(ScraperConfig(output_dir=tmp_path / "out"))

    with pytest.raises(HtmlScrapingError, match="does not exist"):
        stage.scrape_to_pdf("https://docs.example.com/guide")


# ── check_url_reachable ──────────────────────────────────────────────────────


def test_check_url_reachable_rejects_unsupported_scheme() -> None:
    with pytest.raises(HtmlScrapingError, match="Unsupported URL scheme"):
        asyncio.run(check_url_reachable("ftp://example.com/file"))


def test_check_url_reachable_returns_quietly_on_http_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeResponse:
        status_code = 200

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._responses: list[_FakeResponse] = []

        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def head(self, url: str, *args: Any, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    asyncio.run(check_url_reachable("https://docs.example.com/guide"))


def test_check_url_reachable_wraps_request_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._responses: list[_FakeResponse] = []

        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def head(self, url: str, *args: Any, **kwargs: Any) -> None:
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    with pytest.raises(HtmlScrapingError, match="Could not reach URL"):
        asyncio.run(check_url_reachable("https://docs.example.com/guide"))


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_async_scraper(results: list[Any]) -> Any:
    async def fake_scraper(url: str, walk_child_pages: bool) -> list[Any]:
        return results

    return fake_scraper


def test_processing_result_model() -> None:
    result = ProcessingResult(
        target_url="https://docs.example.com/guide",
        markdown_path=Path("/tmp/out.md"),
        pdf_path=Path("/tmp/out.pdf"),
    )
    assert result.target_url == "https://docs.example.com/guide"
