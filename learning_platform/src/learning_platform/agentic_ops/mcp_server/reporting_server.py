"""MCP server exposing DB report tools for triage (FastMCP, consolidated)."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

# Compatibility shims for fastmcp ↔ mcp SDK version skew (MCPError vs McpError, AnyFunction)
try:
    import mcp as _mcp_mod  # type: ignore
    import mcp.shared.exceptions as _mcp_exc  # type: ignore

    if not hasattr(_mcp_exc, "McpError") and hasattr(_mcp_exc, "MCPError"):
        _mcp_exc.McpError = _mcp_exc.MCPError  # type: ignore[attr-defined]
    if not hasattr(_mcp_mod, "McpError") and hasattr(_mcp_exc, "MCPError"):
        _mcp_mod.McpError = _mcp_exc.MCPError  # type: ignore[attr-defined]
except Exception:
    pass
try:
    from typing import Any as _Any  # noqa: F401

    import mcp.types as _mcp_types  # type: ignore

    if not hasattr(_mcp_types, "AnyFunction"):
        _mcp_types.AnyFunction = _Any  # type: ignore[attr-defined]
except Exception:
    pass

try:
    from fastmcp import FastMCP as _FastMCP

    _HAS_FASTMCP = True
    FastMCP = _FastMCP  # type: ignore
except Exception as _fastmcp_err:
    _HAS_FASTMCP = False
    FastMCP = None  # type: ignore
    import warnings

    warnings.warn(
        f"FastMCP import failed ({_fastmcp_err}), falling back to mcp.server.MCPServer",
        stacklevel=2,
    )

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from learning_platform.agentic_ops.contracts.mcp import ReportScope
from learning_platform.agentic_ops.mcp_server.full_triage_reporting_service import (
    FullTreeTriageReportingService,
)
from learning_platform.agentic_ops.mcp_server.mcp_reporting_model import TraversalConfig
from learning_platform.agentic_ops.reporting import TriageReportService

# Force logs to stderr so stdout is reserved for JSON-RPC stdio
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

MCP_REPORT_SERVER_NAME = "master-it-triage-report-service"
STREAMABLE_HTTP_REPORT_PATH = "/mcp/lp/reporting"

# Backward-compatible aliases
MCP_SERVER_NAME = MCP_REPORT_SERVER_NAME
STREAMABLE_HTTP_PATH = STREAMABLE_HTTP_REPORT_PATH


def _get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    """Resolve DB URL via vault (if configured) else DATABASE_URL, then create factory."""
    # Lazy import to avoid circular / import-time side effects
    try:
        from learning_platform.agentic_ops.mcp_server.open_bao import get_effective_db_url

        database_url = get_effective_db_url()
    except Exception as exc:
        logger.warning(
            "open_bao.get_effective_db_url failed, falling back to DATABASE_URL: %s", exc
        )
        database_url = os.getenv(
            "DATABASE_URL",
            "postgresql+asyncpg://postgres_user:secure_password_here@localhost:5433/learning_platform_testing",
        )
    engine = create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


def create_report_mcp_server(
    report_service: Any | None = None,
    full_service: FullTreeTriageReportingService | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> Any:
    """Create the consolidated reporting MCP server (FastMCP preferred, MCPServer fallback).

    Keeps the 3 existing ReportScope tools and adds fetch_full_tree_triage.
    Services are injectable for tests; otherwise singletons are created lazily.
    """
    triage_service = report_service or TriageReportService()
    # Startup hook for legacy reporting service
    if report_service is None:
        try:
            triage_service.ensure_blocks_ready()
        except Exception as exc:
            logger.warning("ensure_blocks_ready failed: %s", exc)

    full_singleton = full_service or FullTreeTriageReportingService()
    # Session factory for FullTree (vault-ready, lazy engine)
    _session_factory = session_factory  # may be None, created per-call if needed

    def _resolve_session_factory() -> async_sessionmaker[AsyncSession]:
        nonlocal _session_factory
        if _session_factory is None:
            _session_factory = _get_async_session_factory()
        return _session_factory

    if _HAS_FASTMCP:
        mcp = FastMCP(MCP_REPORT_SERVER_NAME)  # type: ignore
    else:
        from mcp.server import MCPServer as _FallbackMCPServer  # type: ignore

        mcp = _FallbackMCPServer(MCP_REPORT_SERVER_NAME)  # type: ignore

    @mcp.tool(name="db.report_all_entries")
    async def report_all_entries(
        scope: dict[str, Any],
        cursor: str | None = None,
        page_size: int = 500,
        include_rows: bool = False,
    ) -> dict[str, Any]:
        parsed_scope = ReportScope.model_validate(scope)
        result = await triage_service.report_all_entries(
            scope=parsed_scope,
            cursor=cursor,
            page_size=page_size,
            include_rows=include_rows,
        )
        return result.model_dump(mode="json")

    @mcp.tool(name="db.report_missing_entries")
    async def report_missing_entries(scope: dict[str, Any]) -> list[dict[str, Any]]:
        parsed_scope = ReportScope.model_validate(scope)
        result = await triage_service.report_missing_entries(scope=parsed_scope)
        return [row.model_dump(mode="json") for row in result]

    @mcp.tool(name="db.report_table_page")
    async def report_table_page(
        scope: dict[str, Any],
        table_name: str,
        cursor: str | None = None,
        page_size: int = 200,
    ) -> dict[str, Any]:
        parsed_scope = ReportScope.model_validate(scope)
        return await triage_service.report_table_page(
            scope=parsed_scope,
            table_name=table_name,
            cursor=cursor,
            page_size=page_size,
        )

    @mcp.tool(name="db.fetch_full_tree_triage")
    async def fetch_full_tree_triage(
        start_table: str,
        start_ids: list[Any],
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Traverses up and down the relational schema graph from a starting table and IDs.

        Args:
            start_table: Root table name (e.g., 'lp_documents').
            start_ids: Primary keys / UUIDs to start from.
            config: Optional TraversalConfig (allow_list, block_list, max_depth, default_initial_column).
        """
        t_config: TraversalConfig | None = None
        if config is not None:
            # Safe defaults for missing keys (v1 previously KeyError on partial config)
            t_config = TraversalConfig(
                allow_list=config.get("allow_list"),
                block_list=config.get("block_list"),
                max_depth=config.get("max_depth"),
                default_initial_column=config.get("default_initial_column", "id"),
            )
        try:
            factory = _resolve_session_factory()
            # Boot graph on first run
            if full_singleton.graph is None:
                async with factory() as boot_session:
                    await full_singleton.boot_up(boot_session)
            async with factory() as session:
                report_data = await full_singleton.fetch_full_tree_context(
                    session=session,
                    start_table=start_table,
                    start_ids=start_ids,
                    config=t_config,
                )
            return report_data
        except Exception as err:
            logger.error("fetch_full_tree_triage crashed: %s", err, exc_info=True)
            return {
                "status": "failed",
                "error_type": type(err).__name__,
                "message": str(err),
            }

    return mcp


# Backward-compatible alias
create_mcp_server = create_report_mcp_server


def _get_mcp_instance() -> Any:
    """Return a default MCP instance for CLI entrypoints."""
    return create_report_mcp_server()


# For direct `python -m ...reporting_server` usage (stdio)
try:
    mcp = _get_mcp_instance()
except Exception as exc:
    logger.warning("Failed to create default MCP instance at import: %s", exc)
    mcp = None  # type: ignore


async def run_streamable_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    streamable_http_path: str = STREAMABLE_HTTP_REPORT_PATH,
) -> None:
    server = create_report_mcp_server()
    if _HAS_FASTMCP:
        import asyncio

        await asyncio.to_thread(
            server.run,  # type: ignore
            transport="http",
            host=host,
            port=port,
            path=streamable_http_path,
        )
    else:
        await server.run_streamable_http_async(  # type: ignore
            host=host,
            port=port,
            streamable_http_path=streamable_http_path,
        )


async def run_stdio_server() -> None:
    server = create_report_mcp_server()
    if _HAS_FASTMCP:
        import asyncio

        await asyncio.to_thread(server.run, transport="stdio")  # type: ignore
    else:
        await server.run_stdio_async()  # type: ignore


# Backward-compatible aliases
run_streamable_http_report_server = run_streamable_http_server
run_stdio_report_server = run_stdio_server

if __name__ == "__main__":
    mcp.run()
