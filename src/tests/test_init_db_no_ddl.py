"""init_db must never execute DDL — schema is managed by Alembic migrations only."""

from __future__ import annotations

import asyncio
import inspect
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch


class _AsyncCtx:
    """Reusable async context manager yielding a fixed value."""

    def __init__(self, value: Any) -> None:
        self._value = value

    async def __aenter__(self) -> Any:
        return self._value

    async def __aexit__(self, *exc: Any) -> bool:
        return False


_DDL_RE: re.Pattern[str] = re.compile(r"^\s*(CREATE|ALTER|DROP|TRUNCATE)\b")


def _fake_execute(stmt: Any, *args: Any, **kwargs: Any) -> MagicMock:
    result = MagicMock()
    result.fetchone.return_value = None
    result.scalars.return_value.first.return_value = None
    return result


def test_seed_module_source_has_no_create_all() -> None:
    from database import seed as seed_module

    source: str = inspect.getsource(seed_module)
    assert "create_all" not in source


def test_init_db_runs_seeding_without_ddl() -> None:
    from database import seed as seed_module

    conn = AsyncMock()
    conn.execute = MagicMock(side_effect=_fake_execute)
    executed: list[Any] = []

    async def _record_execute(stmt: Any, *args: Any, **kwargs: Any) -> MagicMock:
        executed.append(stmt)
        return _fake_execute(stmt, *args, **kwargs)

    conn.execute = _record_execute

    with patch.object(seed_module, "engine") as mock_engine:
        mock_engine.begin.return_value = _AsyncCtx(conn)
        asyncio.run(seed_module.init_db())

    # Role/permission seeding still runs against the connection.
    assert len(executed) > 0

    # No metadata create_all path (which previously used conn.run_sync).
    conn.run_sync.assert_not_called()

    # None of the executed statements is a DDL statement.
    for stmt in executed:
        if isinstance(stmt, str):
            assert not _DDL_RE.match(stmt), f"unexpected DDL at startup: {stmt}"
        else:
            rendered: str = str(stmt)
            assert not _DDL_RE.match(rendered), f"unexpected DDL at startup: {rendered}"
