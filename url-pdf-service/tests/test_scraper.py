"""Tests for the url-pdf-service scraper module."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pydantic
import pytest
from fastapi import HTTPException
from pypdf import PdfReader, PdfWriter

from app.html_parser.errors import HtmlScrapingError
from app.html_parser.models import ExtractedPageData, ProcessingResult, ScraperConfig
from app.schemas import ConvertRequest
from app.scraper import (
    _fallback_tree,
    _normalize_url,
    _tree_page_count,
    check_url_reachable,
    merge_tree_to_book,
    scrape_url_to_pdf_bytes,
    url_to_filename,
)


class TestConvertRequest:
    def test_walk_child_pages_defaults_to_true(self) -> None:
        request = ConvertRequest(url="https://example.com/docs")
        assert request.walk_child_pages is True

    def test_walk_child_pages_can_be_disabled(self) -> None:
        request = ConvertRequest(url="https://example.com/docs", walk_child_pages=False)
        assert request.walk_child_pages is False

    def test_rejects_invalid_url(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            ConvertRequest(url="not-a-url")


class TestUrlToFilename:
    def test_basic_url(self) -> None:
        assert url_to_filename("https://example.com") == "example_com.pdf"

    def test_url_with_path(self) -> None:
        result = url_to_filename("https://example.com/path/to/page")
        assert result == "example_com_path_to_page.pdf"

    def test_query_string_stripped(self) -> None:
        result = url_to_filename("https://example.com/page?q=hello&lang=en")
        assert result == "example_com_page.pdf"

    def test_fragment_stripped(self) -> None:
        result = url_to_filename("https://example.com/docs#section-1")
        assert result == "example_com_docs.pdf"

    def test_query_and_fragment_stripped(self) -> None:
        result = url_to_filename("https://example.com/search?q=foo#top")
        assert result == "example_com_search.pdf"

    def test_special_chars_replaced(self) -> None:
        result = url_to_filename("https://docs.python.org/3/library/re.html")
        assert result == "docs_python_org_3_library_re_html.pdf"

    def test_consecutive_underscores_collapsed(self) -> None:
        # Double slashes in path become consecutive underscores → collapsed
        result = url_to_filename("https://example.com//double//slashes")
        # Each '/' → '_', then consecutive '_' → single '_'
        assert "__" not in result

    def test_truncated_to_100_chars(self) -> None:
        long_url = "https://example.com/" + "a" * 200
        result = url_to_filename(long_url)
        # stem should be ≤ 100 chars, plus .pdf
        stem = result[: -len(".pdf")]
        assert len(stem) <= 100
        assert result.endswith(".pdf")

    def test_always_ends_with_pdf(self) -> None:
        assert url_to_filename("https://example.com/page").endswith(".pdf")

    def test_empty_path_gives_domain_only(self) -> None:
        result = url_to_filename("https://example.com/")
        assert "example_com" in result
        assert result.endswith(".pdf")

    def test_empty_url_falls_back_to_document(self) -> None:
        assert url_to_filename("") == "document.pdf"


class TestCheckUrlReachable:
    async def test_rejects_non_http_scheme(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await check_url_reachable("ftp://example.com/file.pdf")
        assert exc_info.value.status_code == 400

    async def test_rejects_invalid_url(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await check_url_reachable("not-a-url")
        assert exc_info.value.status_code == 400


class TestNormalizeUrl:
    def test_strips_trailing_slash(self) -> None:
        assert _normalize_url("https://example.com/docs/") == "https://example.com/docs"

    def test_root_slash_collapses(self) -> None:
        assert _normalize_url("https://example.com/") == "https://example.com"

    def test_strips_query_and_fragment(self) -> None:
        assert (
            _normalize_url("https://example.com/docs/page?q=1#section")
            == "https://example.com/docs/page"
        )

    def test_lowercases_scheme_and_host(self) -> None:
        assert _normalize_url("HTTPS://Example.COM/Docs") == "https://example.com/Docs"

    def test_equivalent_urls_collapse(self) -> None:
        assert _normalize_url("https://example.com") == _normalize_url("https://example.com/")

    def test_relative_url_without_base_returns_bare_path(self) -> None:
        assert _normalize_url("/docs/page") == "/docs/page"

    def test_relative_url_resolved_against_base(self) -> None:
        assert (
            _normalize_url("/docs/page", "https://example.com/guide")
            == "https://example.com/docs/page"
        )

    def test_absolute_url_ignores_base(self) -> None:
        assert (
            _normalize_url("https://other.com/x", "https://example.com/guide")
            == "https://other.com/x"
        )


# ── Tree helpers ───────────────────────────────────────────────────────────────


def test_tree_page_count_counts_all_pages() -> None:
    tree = {
        "units": [
            {
                "groups": [
                    {"pages": [{"url": "https://example.com/1"}, {"url": "https://example.com/2"}]},
                    {"pages": [{"url": "https://example.com/3"}]},
                ]
            }
        ]
    }
    assert _tree_page_count(tree) == 3


def test_fallback_tree_builds_single_page() -> None:
    tree = _fallback_tree("https://example.com/docs")
    assert _tree_page_count(tree) == 1
    assert tree["units"][0]["groups"][0]["pages"][0]["url"] == "https://example.com/docs"


# ── merge_tree_to_book ────────────────────────────────────────────────────────


def _make_tiny_pdf(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    with open(path, "wb") as f:
        writer.write(f)


def test_merge_tree_to_book_builds_outline(tmp_path: Path) -> None:
    page_pdfs = [tmp_path / "one.pdf", tmp_path / "two.pdf"]
    for pdf in page_pdfs:
        _make_tiny_pdf(pdf)

    tree = {
        "start_url": "https://example.com",
        "units": [
            {
                "unit_title": "Unit: Docs",
                "groups": [
                    {
                        "group_title": "General",
                        "pages": [
                            {
                                "title": "One",
                                "url": "https://example.com/one",
                                "pdf_path": str(page_pdfs[0]),
                            },
                            {
                                "title": "Two",
                                "url": "https://example.com/two",
                                "pdf_path": str(page_pdfs[1]),
                            },
                        ],
                    }
                ],
            }
        ],
    }
    out = tmp_path / "book.pdf"
    result = merge_tree_to_book(tree, out)

    assert result.startswith(b"%PDF")
    assert out.is_file()
    reader = PdfReader(str(out))
    assert len(reader.pages) == 2
    assert reader.outline


def test_merge_tree_to_book_raises_when_no_pages(tmp_path: Path) -> None:
    tree = {"start_url": "https://example.com", "units": []}
    with pytest.raises(HTTPException) as exc_info:
        merge_tree_to_book(tree, tmp_path / "book.pdf")
    assert exc_info.value.status_code == 500


# ── scrape_url_to_pdf_bytes orchestration ─────────────────────────────────────


class _FakePage:
    async def close(self) -> None:
        return None


class _FakeContext:
    def __init__(self) -> None:
        self._pages: list[_FakePage] = []

    async def new_page(self) -> _FakePage:
        page = _FakePage()
        self._pages.append(page)
        return page


class _FakeBrowser:
    async def new_context(self, **kwargs: Any) -> _FakeContext:
        return _FakeContext()

    async def close(self) -> None:
        return None


class _FakeChromium:
    async def launch(self, **kwargs: Any) -> _FakeBrowser:
        return _FakeBrowser()


class _FakePlaywright:
    def __init__(self) -> None:
        self.chromium = _FakeChromium()


class _FakePlaywrightContextManager:
    async def __aenter__(self) -> _FakePlaywright:
        return _FakePlaywright()

    async def __aexit__(self, *args: object) -> None:
        return None


def _fake_async_playwright() -> _FakePlaywrightContextManager:
    return _FakePlaywrightContextManager()


class _FakePipelineService:
    def __init__(self, config: ScraperConfig) -> None:
        self.config = config
        self.config.output_dir.mkdir(parents=True, exist_ok=True)

    async def extract_page_data(self, url: str, context: Any) -> ExtractedPageData:
        return ExtractedPageData(
            url=url,
            raw_article_html="<p>hello</p>",
            cleaned_document_html="<p>hello</p>",
        )

    async def render_and_export(
        self, page_data: ExtractedPageData, context: Any, file_prefix: str
    ) -> ProcessingResult:
        md_out = self.config.output_dir / f"{file_prefix}.md"
        pdf_out = self.config.output_dir / f"{file_prefix}.pdf"
        md_out.write_text("# hello", encoding="utf-8")
        _make_tiny_pdf(pdf_out)
        return ProcessingResult(target_url=page_data.url, markdown_path=md_out, pdf_path=pdf_out)


async def _fake_discover(page: Any, start_url: str) -> dict[str, Any]:
    return {
        "start_url": start_url,
        "units": [
            {
                "unit_title": "Unit: Docs",
                "groups": [
                    {
                        "group_title": "General",
                        "pages": [
                            {"title": "One", "url": "https://example.com/one"},
                            {"title": "Two", "url": "https://example.com/two"},
                        ],
                    }
                ],
            }
        ],
    }


def _fake_merge(tree: dict[str, Any], output_filename: Path) -> bytes:
    return b"%PDF fake book"


@pytest.fixture
def _patch_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.scraper.OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("app.scraper.async_playwright", _fake_async_playwright)
    monkeypatch.setattr("app.scraper.DocumentPipelineService", _FakePipelineService)


class TestScrapeUrlToPdfBytes:
    async def test_single_page_returns_pdf_bytes(self, _patch_runtime: None) -> None:
        result = await scrape_url_to_pdf_bytes("https://example.com", walk_child_pages=False)
        assert result.startswith(b"%PDF")

    async def test_tree_mode_returns_merged_bytes(
        self, _patch_runtime: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("app.scraper.discover_universal_structure", _fake_discover)
        monkeypatch.setattr("app.scraper.merge_tree_to_book", _fake_merge)

        result = await scrape_url_to_pdf_bytes("https://example.com", walk_child_pages=True)
        assert result == b"%PDF fake book"

    async def test_empty_tree_falls_back_to_start_url(
        self, _patch_runtime: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _empty_discover(page: Any, start_url: str) -> dict[str, Any]:
            return {"start_url": start_url, "units": []}

        captured: dict[str, Any] = {}

        def _capturing_merge(tree: dict[str, Any], output_filename: Path) -> bytes:
            captured["tree"] = tree
            return b"%PDF fake book"

        monkeypatch.setattr("app.scraper.discover_universal_structure", _empty_discover)
        monkeypatch.setattr("app.scraper.merge_tree_to_book", _capturing_merge)

        result = await scrape_url_to_pdf_bytes("https://example.com", walk_child_pages=True)
        assert result == b"%PDF fake book"
        assert _tree_page_count(captured["tree"]) == 1
        assert captured["tree"]["units"][0]["groups"][0]["pages"][0]["url"] == "https://example.com"

    async def test_all_pages_failed_raises_500(
        self, _patch_runtime: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _FailingService:
            def __init__(self, config: ScraperConfig) -> None:
                self.config = config

            async def extract_page_data(self, url: str, context: Any) -> ExtractedPageData:
                raise RuntimeError("nope")

            async def render_and_export(
                self, page_data: ExtractedPageData, context: Any, file_prefix: str
            ) -> ProcessingResult:
                raise RuntimeError("nope")

        monkeypatch.setattr("app.scraper.DocumentPipelineService", _FailingService)
        monkeypatch.setattr("app.scraper.discover_universal_structure", _fake_discover)

        with pytest.raises(HTTPException) as exc_info:
            await scrape_url_to_pdf_bytes("https://example.com", walk_child_pages=True)
        assert exc_info.value.status_code == 500

    async def test_html_scraping_error_mapped_to_http_status(
        self, _patch_runtime: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _boom(page: Any, start_url: str) -> dict[str, Any]:
            raise HtmlScrapingError("cannot parse page", status_code=422)

        monkeypatch.setattr("app.scraper.discover_universal_structure", _boom)

        with pytest.raises(HTTPException) as exc_info:
            await scrape_url_to_pdf_bytes("https://example.com", walk_child_pages=True)
        assert exc_info.value.status_code == 422
        assert "cannot parse page" in exc_info.value.detail
