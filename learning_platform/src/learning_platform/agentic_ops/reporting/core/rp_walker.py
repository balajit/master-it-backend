"""Graph walker: executes the generated per-table sections.

The walker reads the sections from disk (via ``SqlLoader``) — what is reviewed
is what runs.  For scoped reports it computes each table's in-scope primary key
set by following its ``scoped_keys`` source (down: ``child.fk IN
(:parent_keys)``; up: join to a restricted child), seeded from the block
anchor, then counts/samples rows by ``pk IN (:table_keys)``.  Bound key lists
are chunked to stay within engine IN-clause limits.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from learning_platform.agentic_ops.contracts.mcp import (
    ColumnNullStat,
    ForeignKeyGap,
    TableEntryRow,
)
from learning_platform.agentic_ops.reporting.core.rp_loader import SqlLoader, TableSql
from learning_platform.agentic_ops.reporting.core.rp_registry import block_for_table
from learning_platform.agentic_ops.reporting.core.rp_sql_builder import (
    DownSource,
    EmptySource,
    KeySource,
    SeedSource,
    UnrestrictedSource,
    UpSource,
    adapt_parent_keys,
    build_key_plan,
)
from learning_platform.agentic_ops.reporting.rp_models import ReportWorld, ScopeKind

# Engine IN-clause safety margin (SQLite allows 999 bind parameters; this stays
# well below it while keeping each chunk small enough to review).
CHUNK_SIZE = 500


def _chunks(values: list[Any], size: int) -> Iterator[list[Any]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


class ReportWalk:
    """Per (session, scope) walk state: seeds and per-table key sets."""

    def __init__(
        self,
        *,
        world: ReportWorld,
        loader: SqlLoader,
        session: AsyncSession,
        scope_kind: ScopeKind,
        params: dict[str, Any],
    ) -> None:
        self._world = world
        self._loader = loader
        self._session = session
        self._scope_kind = scope_kind
        self._params = params
        self._plan: dict[str, KeySource] = (
            build_key_plan(world, scope_kind) if scope_kind != "global" else {}
        )
        self._keys: dict[str, set[Any]] = {}
        self._counts: dict[str, int] = {}

    @property
    def scope_kind(self) -> ScopeKind:
        return self._scope_kind

    @property
    def is_global(self) -> bool:
        return self._scope_kind == "global"

    def _tsql(self, table_name: str) -> TableSql:
        return self._loader.table(block_for_table(self._world, table_name), table_name)

    def _section(self, table_name: str, section: str) -> str:
        return self._tsql(table_name).section(section)

    def _statement(self, sql: str, binds: dict[str, Any]) -> Any:
        """Text statement with list-valued binds marked as expanding."""
        statement = text(sql)
        expanding = [
            bindparam(name, expanding=True)
            for name, value in binds.items()
            if isinstance(value, (list, tuple))
        ]
        if expanding:
            statement = statement.bindparams(*expanding)
        return statement

    async def _scalar(self, sql: str, binds: dict[str, Any]) -> int:
        return int(await self._session.scalar(self._statement(sql, binds), binds) or 0)

    async def _rows(self, sql: str, binds: dict[str, Any]) -> list[Any]:
        result = await self._session.execute(self._statement(sql, binds), binds)
        return [row[0] for row in result]

    # ── key computation ────────────────────────────────────────────────────

    async def table_keys(self, table_name: str) -> set[Any]:
        """Return the in-scope primary keys of a table (memoized)."""
        if table_name in self._keys:
            return self._keys[table_name]
        source = self._plan[table_name]
        if isinstance(source, SeedSource):
            keys = set(
                await self._rows(
                    self._section(table_name, f"scoped_seed:{self._scope_kind}"),
                    self._params,
                )
            )
        elif isinstance(source, EmptySource):
            keys = set()
        elif isinstance(source, UnrestrictedSource):
            keys = set(
                await self._rows(
                    self._section(table_name, f"scoped_seed:{self._scope_kind}"),
                    self._params,
                )
            )
        elif isinstance(source, DownSource):
            parent_keys = await self.table_keys(source.parent_table)
            keys = set(await self._run_keys_section(table_name, source, parent_keys))
        else:  # UpSource
            child_keys = await self.table_keys(source.child_table)
            keys = set(await self._run_keys_section(table_name, source, child_keys))
        self._keys[table_name] = keys
        return keys

    async def _run_keys_section(
        self,
        table_name: str,
        source: DownSource | UpSource,
        keys: set[Any],
    ) -> list[Any]:
        sql = self._section(table_name, f"scoped_keys:{self._scope_kind}")
        if isinstance(source, DownSource):
            bound_keys = adapt_parent_keys(list(keys), source.link)
            bind_name = "parent_keys"
        else:
            bound_keys = list(keys)
            bind_name = "child_keys"
        result: list[Any] = []
        for chunk in _chunks(bound_keys, CHUNK_SIZE):
            result.extend(
                await self._rows(
                    sql,
                    {bind_name: chunk},
                )
            )
        return result

    # ── report primitives ──────────────────────────────────────────────────

    async def row_count(self, table_name: str) -> int:
        """Row count of a table within the walk's scope (memoized)."""
        if table_name in self._counts:
            return self._counts[table_name]
        section = "global_count" if self.is_global else f"scoped_count:{self._scope_kind}"
        source: KeySource | None = self._plan.get(table_name)
        if self.is_global or isinstance(source, (UnrestrictedSource, EmptySource)):
            binds: dict[str, Any] = {}
        else:
            keys = await self.table_keys(table_name)
            binds = {"table_keys": list(keys)}
        total = 0
        if "table_keys" in binds:
            chunks = list(_chunks(list(binds["table_keys"]), CHUNK_SIZE)) or [[]]
            for chunk in chunks:
                if not chunk:
                    continue
                total += await self._scalar(
                    self._section(table_name, section),
                    {"table_keys": chunk},
                )
        else:
            total = await self._scalar(self._section(table_name, section), binds)
        self._counts[table_name] = total
        return total

    async def rows(
        self,
        table_name: str,
        *,
        limit: int,
        offset: int,
    ) -> list[TableEntryRow]:
        """Sample rows for a table with limit/offset pagination."""
        section = "global_rows" if self.is_global else f"scoped_rows:{self._scope_kind}"
        source: KeySource | None = self._plan.get(table_name)
        if self.is_global or isinstance(source, UnrestrictedSource):
            binds: dict[str, Any] = {}
        elif isinstance(source, EmptySource):
            binds = {}
        else:
            keys = await self.table_keys(table_name)
            if not keys:
                return []
            if len(keys) > CHUNK_SIZE:
                key_list = list(keys)
                binds = {"table_keys": key_list[offset : offset + limit]}
                offset = 0
            else:
                binds = {"table_keys": list(keys)}
        result = await self._session.execute(
            self._statement(self._section(table_name, section), binds),
            {**binds, "limit": limit, "offset": offset},
        )
        return [TableEntryRow(row_data=dict(row._mapping)) for row in result]

    async def null_stats(self, table_name: str) -> list[ColumnNullStat]:
        """Per-column null/empty counts for required columns."""
        section = (
            "global_null_stats" if self.is_global else f"scoped_null_stats:{self._scope_kind}"
        )
        source: KeySource | None = self._plan.get(table_name)
        if self.is_global or isinstance(source, (EmptySource, UnrestrictedSource)):
            return await self._run_null_stats(table_name, section, {})
        keys = await self.table_keys(table_name)
        per_column: dict[str, list[int]] = {}
        chunks = list(_chunks(list(keys), CHUNK_SIZE)) or [[]]
        for chunk in chunks:
            if not chunk:
                continue
            stats = await self._run_null_stats(
                table_name,
                section,
                {"table_keys": chunk},
            )
            for stat in stats:
                counts = per_column.setdefault(stat.column_name, [0, 0])
                counts[0] += stat.null_count
                counts[1] += stat.empty_string_count
        return [
            ColumnNullStat(
                column_name=name,
                null_count=counts[0],
                empty_string_count=counts[1],
                invalid_count=0,
                required=True,
            )
            for name, counts in per_column.items()
        ]

    async def _run_null_stats(
        self,
        table_name: str,
        section: str,
        binds: dict[str, Any],
    ) -> list[ColumnNullStat]:
        result = await self._session.execute(
            self._statement(self._section(table_name, section), binds),
            binds,
        )
        stats: list[ColumnNullStat] = []
        for row in result:
            stats.append(
                ColumnNullStat(
                    column_name=str(row.column_name),
                    null_count=int(row.null_count or 0),
                    empty_string_count=int(row.empty_string_count or 0),
                    invalid_count=0,
                    required=True,
                )
            )
        return stats

    async def gaps(self, table_name: str) -> list[ForeignKeyGap]:
        """Per-relation orphan counts (global integrity facts)."""
        result = await self._session.execute(
            text(self._section(table_name, "gaps")),
            {},
        )
        gaps: list[ForeignKeyGap] = []
        for row in result:
            gaps.append(
                ForeignKeyGap(
                    relation_name=str(row.relation_name),
                    child_table=str(row.child_table),
                    parent_table=str(row.parent_table),
                    orphan_count=int(row.orphan_count or 0),
                )
            )
        return gaps
