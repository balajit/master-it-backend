"""FastAPI application factory."""

from __future__ import annotations

from dotenv import load_dotenv
from fastapi import FastAPI

from learning_platform.config import Settings, get_settings
from learning_platform.poller import AgentProcessPoller, BookProcessPoller, FilePoller

load_dotenv()

_app_instance: FastAPI | None = None
_poller: FilePoller | None = None
_book_poller: BookProcessPoller | None = None
_agent_poller: AgentProcessPoller | None = None

import logging
from learning_platform.core.logging_setup import init_logging

# 1. Run logging setup ONCE at startup before importing/running app routes
init_logging()

# 2. Initialize FastAPI or app runner
logger = logging.getLogger(__name__)
logger.info("Application starting up...")

async def start_poller() -> None:
    """Start the file poller if not already running."""
    global _poller
    if _poller is not None:
        return
    from learning_platform.api.deps import get_session_factory

    settings = get_settings()
    factory = get_session_factory()
    _poller = FilePoller(upload_path=settings.upload_path, session_factory=factory)
    await _poller.start()


async def stop_poller() -> None:
    """Stop the file poller if running."""
    global _poller
    if _poller is not None:
        await _poller.stop()
        _poller = None


def get_poller_instance() -> FilePoller | None:
    """Return the poller singleton, or ``None`` if not started."""
    return _poller


async def start_book_poller() -> None:
    """Start the book process poller if not already running."""
    global _book_poller
    if _book_poller is not None:
        return
    from learning_platform.api.deps import get_session_factory

    factory = get_session_factory()
    _book_poller = BookProcessPoller(session_factory=factory)
    await _book_poller.start()


async def stop_book_poller() -> None:
    """Stop the book process poller if running."""
    global _book_poller
    if _book_poller is not None:
        await _book_poller.stop()
        _book_poller = None


def get_book_poller_instance() -> BookProcessPoller | None:
    """Return the book poller singleton, or ``None`` if not started."""
    return _book_poller


async def start_agent_poller() -> None:
    """Start the agent process poller if not already running."""
    global _agent_poller
    if _agent_poller is not None:
        return
    from learning_platform.api.deps import get_session_factory

    factory = get_session_factory()
    _agent_poller = AgentProcessPoller(session_factory=factory)
    await _agent_poller.start()


async def stop_agent_poller() -> None:
    """Stop the agent process poller if running."""
    global _agent_poller
    if _agent_poller is not None:
        await _agent_poller.stop()
        _agent_poller = None


def get_agent_poller_instance() -> AgentProcessPoller | None:
    """Return the agent poller singleton, or ``None`` if not started."""
    return _agent_poller


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = settings or get_settings()

    app = FastAPI(
        title="Learning Platform API",
        description=(
            "Document processing, knowledge graph construction, and adaptive learning pipeline."
        ),
        version="0.1.0",
        debug=settings.debug,
        docs_url="/lp/docs",
        redoc_url="/lp/redoc",
        openapi_url="/lp/openapi.json",
    )
    app.state.settings = settings

    from learning_platform.api.routes import courses, documents, health

    app.include_router(health.router)
    app.include_router(
        documents.router,
        prefix="/lp/api/documents",
        tags=["documents"],
    )
    app.include_router(
        courses.router,
        prefix="/lp/api/courses",
        tags=["courses"],
    )

    return app


def get_lp_app() -> FastAPI:
    """Return the LP FastAPI app singleton.

    Always returns the same instance so that the shared ``pipeline_cache``
    is never split across multiple app objects — regardless of whether the
    caller is ``src/main.py`` (mounting) or any other integration point.
    """
    global _app_instance
    if _app_instance is None:
        _app_instance = create_app()
    return _app_instance


app = get_lp_app()
