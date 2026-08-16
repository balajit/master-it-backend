# MCP Reporting — Graph-Driven Triage Reports

Status: Implementation reference. The reporting stack is now graph-centered:
the schema graph is auto-derived from the DB foreign keys and the triage
contract is rebuilt from bidirectional traversal buckets.

## 1. Architecture

```
agentic_ops/
  reporting/
    __init__.py                    # light re-exports (DataRow, TableData, TraversalConfig, ...)
    graph_reporting_service.py     # GraphReportService — the report engine
    scope.py                       # GraphScopeResolver + ScopeSeed: ReportScope -> seeds
    full_triage_reporting_service.py  # FullTreeTriageReportingService — bidirectional graph crawl
    mcp_reporting_model.py         # TraversalConfig, DataRow, TableData, TraversalSuccessResponse
  mcp_server/
    reporting_server.py            # MCP tools; create_report_mcp_server(graph_service=..., session_factory=...)
    sql_metadata_gen.py            # SQLMetadataManager: reflects DB FK constraints into the graph
    triage_service_driver.py       # agent driver consuming FullTreeTriageReportingService
  rules/
    defaults.py                    # deterministic triage rule set (lp_* only)
  triage/
    agent.py                       # evaluates report payloads against the rule set
```

The world registry (`blocks/`, `core/`), the generated-SQL tree (`reporting/sql/`),
`rp_models.py`, `functions.py`, `service.py` (`TriageReportService`) and
`mcp_server/triage_reporting_service.py` were deleted. The triage contract
(`DatabaseEntriesReportPage`, `TableReport`, `MissingEntryTable`,
`ColumnNullStat`, `ForeignKeyGap`, `ReportScope`) is unchanged.

## 2. How a report is produced

1. `GraphReportService._session()` opens a DB session and boots the metadata
   graph once per server lifetime (`FullTreeTriageReportingService.boot_up`).
   The graph is built by `SQLMetadataManager.get_schema_graph`, which reflects
   the Postgres `information_schema` foreign keys for `lp_%` tables into a
   `networkx.DiGraph` (`parent -> child` edges carrying `parent_pk`/`child_fk`).
   No manual registry: adding a table + FK updates the graph automatically.
2. `GraphScopeResolver.resolve` turns the `ReportScope` into traversal seeds:
   - `global` -> every **root** table (no incoming edges) seeded with its
     distinct primary-key values.
   - `document` -> `lp_documents` seeded with the resolved `lp_documents.id`
     (source match against `lp_document_process.abs_path`; UUID fallback).
   - `course` -> `lp_courses` seeded with the course id.
3. `FullTreeTriageReportingService.fetch_full_tree_context` runs an **upstream
   and a downstream BFS sweep** concurrently from each seed, querying each
   table by the edge key sets it collected from its neighbor. Every visited
   node yields a `TableData` bucket (`populated`, `empty_data`, or
   `skipped_by_config`).
4. `GraphReportService._collect_scope_data` merges all buckets by table,
   keeping the highest row count, and rebuilds the triage page:
   - `row_count` from the merged bucket.
   - `required_column_stats` derived from the table's graph-edge columns
     (`parent_pk`/`child_fk`).
   - `foreign_key_gaps` = orphaned child-FK values absent from fetched parent
     PKs, per in-edge; `relation_name` format
     `{parent}.{parent_pk} -> {child}.{child_fk}`.
   - `missing_entry_tables` from a small per-scope expected-non-empty policy
     (see below).
   - `is_expected_non_empty` on `TableReport` mirrors that policy.

### TraversalConfig

`allow_list`, `block_list`, `max_depth`, `default_initial_column` shape the
sweep. Skipped nodes are recorded as `skipped_by_config`.

## 3. Expected-non-empty policy

Kept minimal and data-driven (the block registry is gone):

| Scope | Tables flagged missing when empty |
|---|---|
| `document` | `lp_documents` (warning) |
| `course` | `lp_courses` (warning) |
| `global` | none |

## 4. MCP surface

`mcp_server/reporting_server.py` exposes four tools, all backed by
`GraphReportService` (services injectable for tests):

- `db.report_all_entries(scope, cursor, page_size, include_rows)` — paginated
  triage page (tables sorted by name; last page carries missing-entry tables).
- `db.report_missing_entries(scope)` — missing-entry hints only.
- `db.report_table_page(scope, table_name, cursor, page_size)` — row-level page
  for one reachable table (`MAX_PAGE_ROWS = 5000`).
- `db.fetch_full_tree_triage(start_table, start_ids, config)` — raw traversal
  payload passthrough.

`create_report_mcp_server(graph_service=None, session_factory=None)` lazily
resolves the session factory (vault-ready via `open_bao.get_effective_db_url`,
else `DATABASE_URL`) and the graph service when not injected.

## 5. Triage rules

`rules/defaults.py` (`build_default_rule_set`, v2.0.0) is the deterministic
rule set evaluated by `triage/agent.py`:

- `table_non_empty` on `lp_documents` (warning).
- `cross_table_minimum` `ratio.lp_book_page.to.lp_book_lesson` (warning).

Foreign-key integrity rules were intentionally **not** included: the schema
graph is derived automatically from the DB definitions, so FK validation rules
add nothing over the graph itself. `ForeignKeyGap` payloads remain available on
`TableReport` for diagnostics.

## 6. Tests

- `tests/unit/test_graph_reporting_service.py` — full triage contract from a
  seeded in-memory graph: global/document/course scopes, missing entries,
  pagination, cursors, include_rows, column stats derived from edges, FK-gap
  detection, scope-resolver seeds.
- `tests/unit/test_full_tree_reporting_service.py` — traversal behavior:
  boot-up gating, upstream/downstream sweeps, allow/block lists, `max_depth`,
  empty-data handling, unknown-table errors, default initial column.
- `tests/unit/test_mcp_server.py` — MCP tool exposure (graph-service stubs).
- `tests/unit/test_triage_agent.py` — rule evaluation against report payloads.

Shared fixtures live in `tests/unit/conftest.py`:
`SqliteSQLMetadataManager` builds the graph from the SQLAlchemy `lp_*` model
FKs (Postgres `information_schema` does not exist on SQLite), plus an
in-memory async engine, session factory, and a booted `graph_service`.

## 7. Open items / later passes

- Course-scope resolution through
  `course -> book_shelf/course_documents -> documents -> lp_documents`.
- Additional rules as triage focus expands.
