"""Unit tests for the integration conftest's database guard.

Verifies that ``src/tests/integration/conftest.py`` resolves the test database
URL only to the dedicated ``learning_platform_integration`` database and
refuses every other database, so integration tests can never be aimed at (or
destroy) a shared, dev, or staging database.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

if TYPE_CHECKING:
    from importlib.machinery import ModuleSpec
    from types import ModuleType

_CONFTEST_PATH: Path = Path(__file__).resolve().parent / "integration" / "conftest.py"

_INTEGRATION_DB_NAME: str = "learning_platform_integration"

_OTHER_DB_URL: str = (
    "postgresql+asyncpg://postgres_user:secure_password_here"
    "@localhost:5433/learning_platform_testing"
)
_INTEGRATION_DB_URL: str = (
    "postgresql+asyncpg://user:pass@db.example.com:5434"
    "/learning_platform_integration"
)


def _load_conftest_module(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> ModuleType:
    """Import the integration conftest as a standalone module under a fresh env."""
    if url is None:
        monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("TEST_DATABASE_URL", url)

    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        f"integration_conftest_under_test_{uuid4().hex}", _CONFTEST_PATH
    )
    assert spec is not None and spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_url_points_at_integration_database(monkeypatch: pytest.MonkeyPatch) -> None:
    module: ModuleType = _load_conftest_module(monkeypatch, url=None)
    assert _INTEGRATION_DB_NAME in module.TEST_DATABASE_URL


def test_override_accepted_when_database_is_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module: ModuleType = _load_conftest_module(monkeypatch, url=_INTEGRATION_DB_URL)
    assert module.TEST_DATABASE_URL == _INTEGRATION_DB_URL


def test_override_refused_when_database_is_not_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(RuntimeError, match=_INTEGRATION_DB_NAME):
        _load_conftest_module(monkeypatch, url=_OTHER_DB_URL)
