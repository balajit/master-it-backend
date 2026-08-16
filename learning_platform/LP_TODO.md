# LP_TODO — Reporting refactor work plan

Tracking list for the graph-driven triage reporting build. See
`MCPREPORTING.md` for the full design reference.

## Graph-centered architecture (current)

The schema graph is auto-derived from the DB foreign keys at runtime; reports
are rebuilt from bidirectional traversal buckets. No hand-maintained registry,
no generated SQL tree.

- [x] `reporting/graph_reporting_service.py` — `GraphReportService`: resolves
  `ReportScope`, runs the full-tree traversal, merges `TableData` buckets,
  rebuilds the triage contract (`DatabaseEntriesReportPage`, `TableReport`,
  `MissingEntryTable`, `ColumnNullStat`, `ForeignKeyGap`, `ReportScope`)
- [x] `reporting/full_triage_reporting_service.py` —
  `FullTreeTriageReportingService`: concurrent upstream + downstream BFS sweep
  from each seed; `boot_up`/`boot_status` gating; `allow_list`/`block_list`/
  `max_depth`/`default_initial_column` via `TraversalConfig`
- [x] `reporting/scope.py` — `GraphScopeResolver` + `ScopeSeed`: global seeds
  every root table (no incoming edges); document seeds `lp_documents`
  (source match, UUID fallback); course seeds `lp_courses`
- [x] `reporting/mcp_reporting_model.py` — `TraversalConfig`, `DataRow`,
  `TableData`, `TraversalSuccessResponse`
- [x] `mcp_server/sql_metadata_gen.py` — `SQLMetadataManager`: reflects
  Postgres `information_schema` FKs into the graph (`parent -> child`, edges
  carry `parent_pk`/`child_fk`); booted once per server lifetime
- [x] `mcp_server/reporting_server.py` — 4 MCP tools on `GraphReportService`:
  `db.report_all_entries`, `db.report_missing_entries`,
  `db.report_table_page`, `db.fetch_full_tree_triage`;
  `create_report_mcp_server(graph_service=None, session_factory=None)`
- [x] `mcp_server/triage_service_driver.py` — agent driver over
  `FullTreeTriageReportingService`
- [x] `rules/defaults.py` — `build_default_rule_set` v2.0.0: `table_non_empty`
  on `lp_documents`, `cross_table_minimum`
  `ratio.lp_book_page.to.lp_book_lesson` (FK-integrity rules intentionally
  omitted — the graph is derived from the DB definitions themselves)
- [x] `triage/agent.py` — evaluates report payloads against the rule set
- [x] Tests:
  - [x] `tests/unit/test_graph_reporting_service.py` — triage contract from a
        seeded in-memory graph (global/document/course), missing entries,
        pagination, cursors, include_rows, edge-derived column stats, FK-gap
        detection, scope-resolver seeds
  - [x] `tests/unit/test_full_tree_reporting_service.py` — boot-up gating,
        up/down sweeps, allow/block lists, `max_depth`, empty-data,
        unknown-table errors, default initial column
  - [x] `tests/unit/test_mcp_server.py` — MCP tool exposure (graph-service
        stubs)
  - [x] `tests/unit/test_triage_agent.py` — rule evaluation
  - [x] `tests/unit/conftest.py` — `SqliteSQLMetadataManager` (graph from ORM
        `lp_*` FK metadata), in-memory async engine + session factory, booted
        `graph_service`
- [x] Deleted legacy stack: `reporting/core/` (registry, SQL builder, walker,
  loader, bootstrap, `rp_models.py`), `reporting/blocks/`, `reporting/sql/`,
  `reporting/functions.py`, `reporting/service.py`, `reporting_server_v1.py`,
  `triage_reporting_service.py`; `db.report_blocks`/`db.report_dependency_chain`
  removed
- [x] Docs updated: `MCPREPORTING.md` rewritten for the graph design
- [x] `uv run ruff check .` / `uv run ruff format .` clean
- [x] `uv run pytest` green (777 passed; 12 pre-existing env errors in
  `tests/server/test_poller_db_state.py` require DATABASE_URL/S3/JWT config)
