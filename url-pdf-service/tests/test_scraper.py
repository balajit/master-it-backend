"""Tests for the url-pdf-service scraper module."""

from __future__ import annotations

import pydantic
import pytest
from fastapi import HTTPException

from app.schemas import ConvertRequest
from app.scraper import (
    _is_pdf_content,
    _is_text_content,
    _render_body_html,
    check_url_reachable,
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


class TestContentDetection:
    def test_markdown_by_url_extension(self) -> None:
        assert _is_text_content("https://example.com/readme.md", "text/html") is True

    def test_txt_by_url_extension(self) -> None:
        assert _is_text_content("https://example.com/notes.txt", "text/html") is True

    def test_markdown_by_content_type(self) -> None:
        assert _is_text_content("https://example.com/doc", "text/markdown; charset=utf-8") is True

    def test_plain_text_by_content_type(self) -> None:
        assert _is_text_content("https://example.com/doc", "text/plain; charset=utf-8") is True

    def test_html_page_is_not_text(self) -> None:
        assert _is_text_content("https://example.com/page", "text/html; charset=utf-8") is False

    def test_pdf_by_url_extension(self) -> None:
        assert _is_pdf_content("https://example.com/manual.pdf", "application/octet-stream") is True

    def test_pdf_by_content_type(self) -> None:
        assert _is_pdf_content("https://example.com/download", "application/pdf") is True

    def test_html_page_is_not_pdf(self) -> None:
        assert _is_pdf_content("https://example.com/page", "text/html; charset=utf-8") is False


class TestRenderBodyHtml:
    def test_markdown_converts_heading(self) -> None:
        result = _render_body_html("# Hello World", "text/markdown", "https://example.com/a.md")
        assert "<h1" in result

    def test_markdown_renders_fenced_code_block(self) -> None:
        result = _render_body_html(
            "```py\nprint('hi')\n```", "text/markdown", "https://example.com/a.md"
        )
        assert "<pre" in result or "<code" in result

    def test_plain_text_wrapped_in_pre(self) -> None:
        result = _render_body_html("hello world", "text/plain", "https://example.com/a.txt")
        assert result.startswith("<pre")

    def test_plain_text_escapes_html(self) -> None:
        result = _render_body_html(
            "<script>alert(1)</script>", "text/plain", "https://example.com/a.txt"
        )
        assert "<script>" not in result
