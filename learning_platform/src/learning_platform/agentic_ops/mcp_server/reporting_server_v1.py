import json
import logging
import sys
from typing import List, Optional  # noqa: UP035

from fastmcp import FastMCP

# Import your existing async reporting services and configurations
from full_triage_reporting_service import FullTreeTriageReportingService, TraversalConfig


import os
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

#Force all internal log messages to stderr so stdout is reserved for JSON-RPC stdio
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# 1. Define your Database Connection URL (must use an async driver like asyncpg or asyncmy)
# Example: postgresql+asyncpg://user:password@localhost:5432/dbname
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://postgres_user:secure_password_here@localhost:5433/learning_platform_testing"

)

# 2. Create the Async Engine
# pool_pre_ping=True prevents stale connections from crashing long-running MCP servers
engine = create_async_engine(
    DATABASE_URL,
    echo=False,  # Set to True for SQL logging during dev
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

# 3. Create the Async Session Factory
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # Essential for async to prevent detached instance errors
    autoflush=False,
)

#

# Initialize FastMCP Server
mcp = FastMCP("Triage Reporting Server")

# Instantiate global service singleton (graph state persists across calls)
crawler_singleton = FullTreeTriageReportingService()


@mcp.tool()
async def fetch_full_tree_triage(
    start_table: str, start_ids: list, config: dict = None
) -> str:
    """Traverses up and down the relational database schema graph from a starting table and list of primary keys.

    Args:
        start_table: The root table name to begin search (e.g., 'lp_orders').
        start_ids: Primary keys or UUIDs to start tracing from.
        config: Optional filtering rules (allow_list, block_list, max_depth).
    """
    t_config : TraversalConfig|None = None

    if config is not None:
        t_config = TraversalConfig(
            allow_list=config["allow_list"],
            block_list=config["block_list"],
            max_depth=config["max_depth"],
            default_initial_column=config["default_initial_column"],

        )
    try:
        # Boot up schema graph on first run
        if crawler_singleton.graph is None:
            async with async_session_factory() as boot_session:
                await crawler_singleton.boot_up(boot_session)

        # Isolated session per query execution
        async with async_session_factory() as session:
            report_data = await crawler_singleton.fetch_full_tree_context(
                session=session,
                start_table=start_table,
                start_ids=start_ids,
                config=t_config,
            )

        return json.dumps(report_data, indent=2, default=str)

    except Exception as err:
        logger.error(f"❌ Triage tool crashed: {err}", exc_info=True)
        return json.dumps(
            {
                "status": "failed",
                "error_type": type(err).__name__,
                "message": str(err),
            },
            indent=2,
        )


if __name__ == "__main__":
    mcp.run()
