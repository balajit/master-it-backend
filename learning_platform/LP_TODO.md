# LP_TODO — Reporting refactor work plan

Tracking list for the data-driven triage reporting build. See
`MCPREPORTING.md` for the full design reference.

## Done

- [x] Design documented in `MCPREPORTING.md`
- [x] This tracking file + `FUTURE_CHANGES.md` updated

## Build

- [x] `reporting/core/rp_registry.py` + `rp_models.py` — `TableSpec`, `LinkSpec`
  (`FkLink`/`ValueLink`/`PathLink`), `BlockSpec`, graph validation
- [x] `reporting/core/rp_scope.py` — `ScopeResolver` (global/document; course
  for legacy only; pluggable for later course→lp)
- [x] Blocks: `pipeline`, `book`, `study_plan`, `content`, `agent_outputs`,
  `course_legacy` (shared `LP_DOC_SCOPE_ANCHOR` in `blocks/defaults.py`)
- [x] `reporting/functions.py` — bundles: `study_plan`, `course`, `document`,
  `all`
- [x] Refactor `reporting/service.py` — delete `_TABLES`, `_FK_SPECS`,
  `_REQUIRED_COLUMNS`, `_EXPECTED_NON_EMPTY`, `_scope_sql`; keep public
  contract; add `report_blocks` + `report_dependency_chain`
- [x] Wire `ensure_blocks()` into `mcp_server/reporting_server.py`
  (`create_report_mcp_server` startup)

## DAG walker build (per-table SQL files)

- [x] `reporting/core/rp_sql_builder.py` — one file per table
  (`sql/<block>/<table>.sql`, ~37 files) with `-- === <section> ===` markup;
  `build_key_plan` (Seed/Empty/Unrestricted/Down/Up sources); `adapt_parent_keys`
  for uuid-normalised value links; `expected_sections`/`expected_binds`
- [x] `reporting/core/rp_walker.py` — `ReportWalk`: seed anchors, topo walk,
  memoised `table_keys`/`row_count`, `rows`, `null_stats`, global `gaps`;
  chunked expanding IN binds (`CHUNK_SIZE = 500`)
- [x] `reporting/core/rp_loader.py` — `SqlLoader` reads + caches section files
- [x] `reporting/core/rp_bootstrap.py` — `world_fingerprint` v2 +
  `ensure_blocks`/`verify_blocks` (exact text, section set, compiled binds)
- [x] Deleted `reporting/core/rp_generator.py` and `rp_executor.py`
- [x] `reporting/service.py` rewired over `ReportWalk` (public contract,
  report ids, `_BASE_TABLE_ORDER`, bundles preserved)
- [x] Tests:
  - [x] `tests/unit/test_report_sql_builder.py` — deterministic
        one-file-per-table generation; `verify_blocks`; section parse
        round-trip; key plans; walker counts/orphans/rows/null-stats on
        in-memory SQLite; fingerprint + stale-tree regeneration
  - [x] `tests/unit/test_report_service_blocks.py` — block/bundle reports,
        orphan detection, pagination, doc-scope resolution, binary-safe rows
  - [x] `tests/unit/test_report_registry.py` — graph integrity + lp_* coverage
- [x] Docs updated: `MCPREPORTING.md` describes the DAG/section design
- [x] `uv run ruff check .` / `uv run ruff format .` clean
- [x] `uv run pytest` green (777 passed; 12 pre-existing env errors in
  `tests/server/test_poller_db_state.py` require DATABASE_URL/S3/JWT config)
