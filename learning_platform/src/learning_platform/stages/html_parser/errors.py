"""Domain exceptions for the HTML scraper stage.

The scraper layer must not depend on FastAPI or any HTTP framework.
API routes translate these exceptions into HTTP responses.
"""

from __future__ import annotations


class HtmlScrapingError(RuntimeError):
    """Raised when a web page cannot be scraped or converted.

    ``status_code`` is an optional hint for API routes to map the error to
    an appropriate HTTP status (e.g. 408 for timeouts, 422 for unloadable
    pages). It is ``None`` when the error is not request-scoped.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
