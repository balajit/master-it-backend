"""Integration test configuration and shared fixtures.

These tests connect exclusively to the dedicated integration database
``learning_platform_integration``.  The suite NEVER drops, truncates, or
rebuilds any database or schema — ``alembic upgrade head`` only applies the
pending additive migrations.  A ``TEST_DATABASE_URL`` override is accepted only
when it points at the integration database; any other database is refused.

If the database is unreachable, all tests in this package are automatically
skipped via the `db_engine` fixture.

Run integration tests only:
    uv run pytest src/tests/integration/ -v

Run with a custom DB URL (must still name the integration database):
    TEST_DATABASE_URL=... uv run pytest src/tests/integration/ -v
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse, urlunparse

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator
    from typing import Any

# Ensure src/ is importable when running pytest from the project root.
_src_dir: str = str(Path(__file__).resolve().parent.parent.parent)
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

ROOT: Path = Path(__file__).resolve().parent.parent.parent.parent


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# The integration suite is hard-bound to this one database and no other.  It is
# the only database these tests may ever connect to.  The schema is never
# dropped, truncated, or rebuilt — only ``alembic upgrade head`` (purely
# additive) runs against it.  A ``TEST_DATABASE_URL`` override is honoured only
# when it names the integration database; pointing it anywhere else is refused.
_INTEGRATION_DB_NAME: str = "learning_platform_integration"

_DEFAULT_TEST_DB_URL: str = (
    "postgresql+asyncpg://postgres_user:secure_password_here"
    f"@localhost:5434/{_INTEGRATION_DB_NAME}"
)


def _resolve_test_database_url() -> str:
    """Return the validated database URL used by the integration suite.

    Refuses any URL whose database name is not the dedicated integration
    database, so these tests can never be aimed at (or destroy) a shared, dev,
    or staging database.
    """
    url: str = os.environ.get("TEST_DATABASE_URL", _DEFAULT_TEST_DB_URL)
    db_name: str = urlparse(url).path.lstrip("/")
    if db_name != _INTEGRATION_DB_NAME:
        raise RuntimeError(
            "Integration tests may only connect to the dedicated "
            f"'{_INTEGRATION_DB_NAME}' database, but TEST_DATABASE_URL points "
            f"at '{db_name}'. Refusing to proceed."
        )
    return url


TEST_DATABASE_URL: str = _resolve_test_database_url()


async def _ensure_database_exists(database_url: str) -> None:
    """Create the test database if it does not exist yet.

    Mirrors ``alembic/env.py:_ensure_database_exists`` so a fresh checkout can
    run integration tests without a manual database setup step.  Only ever
    creates the integration database; it never drops or truncates anything.
    """
    import asyncpg

    parsed = urlparse(database_url.replace("postgresql+asyncpg://", "postgresql://"))
    db_name: str = parsed.path.lstrip("/")
    admin_url: str = urlunparse(parsed._replace(path="/postgres"))

    conn = await asyncpg.connect(dsn=admin_url)
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", db_name
        )
        if not exists:
            # Database names cannot be parameterised in DDL
            await conn.execute(f'CREATE DATABASE "{db_name}"')
    finally:
        await conn.close()

# ---------------------------------------------------------------------------
# Session-scoped engine — created once per pytest session
# ---------------------------------------------------------------------------


def _run_alembic_upgrade() -> subprocess.CompletedProcess[str]:
    """Apply migrations (alembic upgrade head) against the test DB.

    Keeps alembic as the single source of truth for the schema and prevents
    drift between ``create_all``-built test schemas and migrations.
    """
    env: dict[str, str] = os.environ.copy()
    env["DATABASE_URL"] = TEST_DATABASE_URL
    return subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db_engine() -> AsyncGenerator[AsyncEngine, None]:
    """Create an async engine connected to the integration Postgres DB.

    Skips the entire session if the database is unreachable.  The schema is
    brought up to date with ``alembic upgrade head`` (additive only) before the
    session starts; nothing is dropped, truncated, or rebuilt, and no schema
    cleanup runs at teardown.
    """
    engine: AsyncEngine = create_async_engine(
        TEST_DATABASE_URL, echo=False, poolclass=NullPool
    )

    try:
        await _ensure_database_exists(TEST_DATABASE_URL)
        proc: subprocess.CompletedProcess[str] = await asyncio.to_thread(
            _run_alembic_upgrade
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"`alembic upgrade head` failed\nstdout:\n{proc.stdout}\n"
                f"stderr:\n{proc.stderr}"
            )
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO users (id, email, name, picture_url, phone)
                    VALUES (1000000, 'integration@example.com', 'Integration User', '', '')
                    ON CONFLICT (id) DO NOTHING
                    """
                )
            )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL not reachable at {TEST_DATABASE_URL}: {exc}")

    yield engine

    await engine.dispose()


# ---------------------------------------------------------------------------
# Function-scoped session — each test gets a rolled-back transaction
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(loop_scope="session")
async def db_session(db_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Yield an AsyncSession that is rolled back after each test.

    This keeps tests fully isolated without truncating tables.
    """
    async_session_factory = sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session_factory() as session, session.begin():
        yield session
        await session.rollback()


# ---------------------------------------------------------------------------
# FastAPI test app — auth bypassed, engine pointed at test DB
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mock_user() -> dict[str, Any]:
    """Fake authenticated user injected via dependency_overrides."""
    return {
        "id": 1000000,
        "email": "integration@example.com",
        "name": "Integration User",
        "picture_url": "",
        "phone": "",
        "auth_provider": "local",
        "roles": ["Admin"],
        "permissions": ["course:browse", "course:manage"],
    }


@pytest.fixture(scope="session")
def app(mock_user: dict[str, Any]):
    """FastAPI app with auth overridden and engine pointed at test DB.

    The DATABASE_URL env var is set before importing main so the module-level
    engine singleton picks up the test URL.
    """
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    os.environ.setdefault("JWT_SECRET", "test-integration-secret")

    from auth import get_current_user
    from main import app as _app

    _app.dependency_overrides[get_current_user] = lambda: mock_user
    return _app


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(
    app, mock_user: dict[str, Any], db_engine: AsyncEngine
) -> AsyncGenerator[AsyncClient, None]:
    """HTTP test client wired to the integration app.

    Session-scoped so the FastAPI lifespan (startup/shutdown) only runs once.
    Auth override is re-applied by the ``_reapply_auth`` autouse fixture so
    the parent conftest's ``clear_dependency_overrides`` wipe is harmless.
    """
    from auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: mock_user

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as ac:
        yield ac


@pytest.fixture(autouse=True)
def _reapply_auth(app, mock_user: dict[str, Any]) -> Generator[None, None, None]:
    """Re-apply the auth override before each test.

    The parent conftest (src/tests/conftest.py) has an autouse fixture that
    clears ``dependency_overrides`` after every test.  This fixture re-sets
    the integration auth override before each test so the client stays
    authenticated throughout the session.

    We do NOT re-apply after yield (teardown) so the clear from the parent
    conftest is effective for non-integration tests that run afterward.
    """
    from auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: mock_user
    yield
