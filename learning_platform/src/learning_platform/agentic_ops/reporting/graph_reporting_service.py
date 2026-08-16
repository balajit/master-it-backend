"""Graph-backed scope reporting service.

Resolves a ``ReportScope`` into traversal seeds (``GraphScopeResolver``),
sweeps the schema graph with ``FullTreeTriageReportingService`` and rebuilds
the unchanged triage contract (``DatabaseEntriesReportPage``,
``TableReport``, ``MissingEntryTable``, ...) from the traversal ``TableData``.

The world registry (``blocks/``, ``core/``) that previously owned required
columns and expected-non-empty rules is gone; required columns are derived
from graph edge attributes (``parent_pk`` / ``child_fk``) and the
expected-non-empty policy is a small per-scope map below.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from math import ceil
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from learning_platform.agentic_ops.contracts.mcp import (
    ColumnNullStat,
    DatabaseEntriesReportPage,
    ForeignKeyGap,
    MissingEntryTable,
    ReportScope,
    TableEntryRow,
    TableReport,
)
from learning_platform.agentic_ops.reporting.full_triage_reporting_service import (
    FullTreeTriageReportingService,
)
from learning_platform.agentic_ops.reporting.mcp_reporting_model import (
    TableData,
    TraversalConfig,
)
from learning_platform.agentic_ops.reporting.scope import GraphScopeResolver
from learning_platform.api.deps import get_session_factory

DETAILS_SAMPLE_LIMIT = 10
MAX_PAGE_ROWS = 5000

# Expected-non-empty policy: per scope kind, tables whose absence of rows is a
# real gap for the triage agent. Kept minimal and data-driven (the block
# registry is gone); extends as scope resolution chains grow.
_EXPECTED_NON_EMPTY: dict[str, dict[str, str]] = {
    "document": {"lp_documents": "warning"},
    "course": {"lp_courses": "warning"},
    "global": {},
}


class GraphReportService:
    """Produce the triage report contract from graph traversal data."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        full_service: FullTreeTriageReportingService | None = None,
        scope_resolver: GraphScopeResolver | None = None,
    ) -> None:
        self._session_factory = session_factory or get_session_factory()
        self._full_service = full_service or FullTreeTriageReportingService()
        self._scope_resolver = scope_resolver or GraphScopeResolver()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session, booting the metadata graph once per server lifetime."""
        async with self._session_factory() as session:
            if self._full_service.graph is None:
                await self._full_service.boot_up(session)
            yield session

    async def _collect_scope_data(
        self,
        *,
        session: AsyncSession,
        scope: ReportScope,
    ) -> dict[str, TableData]:
        """Resolve the scope into seeds and merge all traversal buckets by table."""
        seeds = await self._scope_resolver.resolve(
            session=session,
            scope=scope,
            graph=self._full_service.graph,
        )
        merged: dict[str, TableData] = {}
        for seed in seeds:
            payload = await self._full_service.fetch_full_tree_context(
                session=session,
                start_table=seed.start_table,
                start_ids=seed.start_ids,
                config=TraversalConfig(default_initial_column=seed.start_column),
            )
            for bucket in (payload["upstream_data"], payload["downstream_data"]):
                for name, dumped in bucket.items():
                    table_data = TableData.model_validate(dumped)
                    if name not in merged or table_data.row_count > merged[name].row_count:
                        merged[name] = table_data
        return merged

    async def report_all_entries(
        self,
        *,
        scope: ReportScope,
        cursor: str | None,
        page_size: int,
        include_rows: bool,
    ) -> DatabaseEntriesReportPage:
        async with self._session() as session:
            merged = await self._collect_scope_data(session=session, scope=scope)

        table_names = sorted(merged)
        safe_page_size = max(1, min(page_size, len(table_names) or 1))
        page_index = self._parse_cursor(cursor)
        total_pages = max(1, ceil(len(table_names) / safe_page_size))
        if page_index >= total_pages:
            raise ValueError("Cursor is out of range")

        start = page_index * safe_page_size
        end = min(len(table_names), start + safe_page_size)
        page_tables = table_names[start:end]
        next_cursor = str(page_index + 1) if end < len(table_names) else None

        reports = [
            self._build_table_report(
                scope=scope,
                table_name=table_name,
                table_data=merged[table_name],
                merged=merged,
                include_rows=include_rows,
            )
            for table_name in page_tables
        ]

        missing_tables: list[MissingEntryTable] = []
        if next_cursor is None:
            missing_tables = self._build_missing_entry_tables(scope=scope, merged=merged)

        return DatabaseEntriesReportPage(
            report_id=self._build_report_id(scope),
            generated_at=datetime.now(UTC),
            scope=scope,
            tables=reports,
            missing_entry_tables=missing_tables,
            next_cursor=next_cursor,
        )

    async def report_missing_entries(
        self,
        *,
        scope: ReportScope,
    ) -> list[MissingEntryTable]:
        async with self._session() as session:
            merged = await self._collect_scope_data(session=session, scope=scope)
        return self._build_missing_entry_tables(scope=scope, merged=merged)

    async def report_table_page(
        self,
        *,
        scope: ReportScope,
        table_name: str,
        cursor: str | None,
        page_size: int,
    ) -> dict[str, Any]:
        async with self._session() as session:
            merged = await self._collect_scope_data(session=session, scope=scope)

        if table_name not in merged:
            raise ValueError(f"Table '{table_name}' is not in the reachable report scope")

        table_data = merged[table_name]
        row_offset = self._parse_cursor(cursor)
        safe_page_size = max(1, min(page_size, MAX_PAGE_ROWS))

        rows = [
            TableEntryRow(row_data=row.row_data)
            for row in table_data.data[row_offset : row_offset + safe_page_size]
        ]

        next_cursor = None
        if row_offset + safe_page_size < table_data.row_count:
            next_cursor = str(row_offset + safe_page_size)

        return {
            "table_name": table_name,
            "row_count": table_data.row_count,
            "rows": [row.model_dump(mode="json") for row in rows],
            "next_cursor": next_cursor,
        }

    async def fetch_full_tree_context(
        self,
        *,
        start_table: str,
        start_ids: list[Any],
        config: TraversalConfig | None = None,
    ) -> dict[str, Any]:
        """Passthrough to the underlying traversal engine (MCP tool uses it directly)."""
        async with self._session() as session:
            return await self._full_service.fetch_full_tree_context(
                session=session,
                start_table=start_table,
                start_ids=start_ids,
                config=config,
            )

    # ── internal ───────────────────────────────────────────────────────────

    def _build_table_report(
        self,
        *,
        scope: ReportScope,
        table_name: str,
        table_data: TableData,
        merged: dict[str, TableData],
        include_rows: bool,
    ) -> TableReport:
        rows: list[TableEntryRow] = []
        if include_rows:
            rows = [
                TableEntryRow(row_data=row.row_data)
                for row in table_data.data[:DETAILS_SAMPLE_LIMIT]
            ]
        return TableReport(
            table_name=table_name,
            row_count=table_data.row_count,
            required_column_stats=self._column_stats(table_name=table_name, table_data=table_data),
            foreign_key_gaps=self._foreign_key_gaps(table_name=table_name, merged=merged),
            rows=rows,
            is_expected_non_empty=table_name in _EXPECTED_NON_EMPTY.get(scope.kind, {}),
        )

    def _required_columns(self, table_name: str) -> list[str]:
        """Columns participating in graph edges for this table (parent_pk/child_fk)."""
        graph = self._full_service.graph
        if graph is None:
            return []
        columns: list[str] = []
        for _, _, edge_data in graph.in_edges(table_name, data=True):
            column = edge_data["child_fk"]
            if column not in columns:
                columns.append(column)
        for _, _, edge_data in graph.out_edges(table_name, data=True):
            column = edge_data["parent_pk"]
            if column not in columns:
                columns.append(column)
        return columns

    def _column_stats(
        self,
        *,
        table_name: str,
        table_data: TableData,
    ) -> list[ColumnNullStat]:
        stats: list[ColumnNullStat] = []
        for column in self._required_columns(table_name):
            null_count = 0
            empty_string_count = 0
            for row in table_data.data:
                value = row.get(column)
                if value is None:
                    null_count += 1
                elif isinstance(value, str) and value.strip() == "":
                    empty_string_count += 1
            stats.append(
                ColumnNullStat(
                    column_name=column,
                    null_count=null_count,
                    empty_string_count=empty_string_count,
                    invalid_count=0,
                    required=True,
                )
            )
        return stats

    def _foreign_key_gaps(
        self,
        *,
        table_name: str,
        merged: dict[str, TableData],
    ) -> list[ForeignKeyGap]:
        """Orphaned child references: child-FK values absent from fetched parent PKs."""
        graph = self._full_service.graph
        if graph is None:
            return []
        child_data = merged.get(table_name)
        if child_data is None or child_data.row_count == 0:
            return []
        gaps: list[ForeignKeyGap] = []
        for parent, _, edge_data in graph.in_edges(table_name, data=True):
            child_fk = edge_data["child_fk"]
            child_fk_values = {
                row.get(child_fk) for row in child_data.data if row.get(child_fk) is not None
            }
            parent_data = merged.get(parent)
            if parent_data is None:
                continue
            parent_pk_values = {
                row.get(edge_data["parent_pk"])
                for row in parent_data.data
                if row.get(edge_data["parent_pk"]) is not None
            }
            orphans = child_fk_values - parent_pk_values
            if not orphans:
                continue
            relation_name = f"{parent}.{edge_data['parent_pk']} -> {table_name}.{child_fk}"
            gaps.append(
                ForeignKeyGap(
                    relation_name=relation_name,
                    child_table=table_name,
                    parent_table=parent,
                    orphan_count=len(orphans),
                    sample_orphans=[{child_fk: value} for value in sorted(orphans)][:5],
                )
            )
        return gaps

    def _build_missing_entry_tables(
        self,
        *,
        scope: ReportScope,
        merged: dict[str, TableData],
    ) -> list[MissingEntryTable]:
        policy = _EXPECTED_NON_EMPTY.get(scope.kind, {})
        missing: list[MissingEntryTable] = []
        for table_name, severity in policy.items():
            table_data = merged.get(table_name)
            observed = int(table_data.row_count) if table_data is not None else 0
            if observed > 0:
                continue
            missing.append(
                MissingEntryTable(
                    table_name=table_name,
                    severity=severity,
                    reason=f"{table_name} has no rows in scope",
                    expected_rule="table_non_empty",
                    observed_row_count=observed,
                    related_tables=self._related_tables(table_name),
                )
            )
        return missing

    def _related_tables(self, table_name: str) -> list[str]:
        graph = self._full_service.graph
        if graph is None:
            return []
        return sorted(graph.successors(table_name))

    def _build_report_id(self, scope: ReportScope) -> str:
        if scope.kind == "course" and scope.course_id is not None:
            return f"triage-report:course:{scope.course_id}"
        if scope.kind == "document" and scope.document_id:
            return f"triage-report:document:{scope.document_id}"
        return "triage-report:global"

    def _parse_cursor(self, cursor: str | None) -> int:
        if not cursor:
            return 0
        try:
            value = int(cursor)
        except ValueError as exc:
            raise ValueError("Invalid cursor") from exc
        if value < 0:
            raise ValueError("Cursor must be >= 0")
        return value
