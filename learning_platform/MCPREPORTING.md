# MCP Reporting — DAG-Driven Triage Reports

Status: Design + implementation reference. The DAG walker build is complete.

## 1. Problem

`src/learning_platform/agentic_ops/reporting/service.py` (`TriageReportService`,
~660 lines) was hardcoded and unmanageable:

- `_TABLES`, `_REQUIRED_COLUMNS`, `_FK_SPECS`, `_EXPECTED_NON_EMPTY` were static
  tuples/dicts.
- `_scope_sql()` was a giant if/elif ladder hand-writing FROM/JOIN/WHERE per
  (table, scope) at runtime.
- `_foreign_key_gaps()` only checked the 5 legacy course relations — the entire
  `lp_*` chain was never gap-checked.
- Course scope returned `1=0` for every `lp_*` table.
- Document-scope resolution of `lp_documents.id` relied on
  `documents.storage_path` (relative) + `Path.resolve()` against process CWD —
  fragile.

Goal: data-driven, block/module-based reports. A registry describes the tables
participating in study-plan creation; the **DAG** treats tables as nodes and
links as edges; one **reviewable SQL file per table** is emitted at startup;
a **walker** seeds scoped reports from block anchors and walks parent→child
via bound key sets. The generated SQL is written to an external file tree at
server startup for verification and debugging — what is reviewed is what runs.

## 2. Architecture

Blocks are internal logic. Outward-facing MCP tools are **function bundles**
that group related blocks.

```
reporting/
  core/
    rp_registry.py        # TableSpec, LinkSpec (FkLink/ValueLink/PathLink), BlockSpec, graph validation
    rp_sql_builder.py     # one file per table; -- === <section> === markup; key plans; generation
    rp_walker.py          # ReportWalk: seeds + topo walk, chunked IN queries, counts/rows/null-stats/gaps
    rp_scope.py           # ScopeResolver: scope -> bound params
    rp_loader.py          # SqlLoader: read + cache section files from disk
    rp_bootstrap.py       # ensure_blocks(): generate + write + verify at server startup
  blocks/
    pipeline/             # lp_document_process -> pipeline tables
    book/                 # lp_book_chapter -> lesson -> page -> item; lp_agent_process
    study_plan/           # lp_study_plans, milestones, lessons, checkpoints; lp_learning_units
    content/              # concepts, knowledge graphs, annotations
    agent_outputs/        # lp_keywords/summaries/quiz/practice/flashcards + progress/completions
    course_legacy/        # documents, courses, course_documents, units, sections, lessons, enrollments
  functions.py            # named bundles (study_plan, course, document, all)
  service.py              # TriageReportService: same public methods, walker internals
  sql/                    # generated file tree (written at startup)
```

`rp_generator.py` and `rp_executor.py` were deleted: there is no runtime
template assembly anymore. The builder emits sections; the walker executes
them.

## 3. Verified table graph (persistence layer + live DB)

Sources: `infrastructure/persistence/models/*.py`, live Postgres FK
constraints, pipeline write paths (`service.py`, `book_pipeline.py`,
`poller.py`).

```
pipeline (root: lp_document_process)
├─ lp_pipeline_logs                      FK document_process_id
└─ lp_documents                          PathLink: lp_documents.source = lp_document_process.abs_path
   ├─ lp_book_process                    ValueLink document_id (VARCHAR(36) -> uuid cast)
   ├─ lp_document_images                 ValueLink document_id (no DB FK by design) — binary-safe rows
   ├─ lp_reviewer_run                    FK resolved_lp_documents_id
   │  └─ lp_reviewer_page_result         FK reviewer_run_id (+ lp_documents_id secondary)
   ├─ lp_book_chapter                    FK document_id
   │  └─ lp_book_lesson                  FK chapter_id
   │     ├─ lp_book_page                 FK lesson_id
   │     │  └─ lp_book_item              FK page_id
   │     ├─ lp_agent_lesson_progress     ValueLink document_id/lesson_id/agent_process_id
   │     └─ lp_agent_lesson_completions  ValueLink document_id/lesson_id/agent_process_id
   ├─ lp_agent_process                   ValueLink document_id (VARCHAR)
   ├─ lp_study_plans                     FK document_id
   │  ├─ lp_milestones                   FK study_plan_id
   │  │  └─ lp_checkpoints               FK milestone_id (secondary: study_plan_id)
   │  └─ lp_lessons                      FK study_plan_id (secondary: unit_id->lp_learning_units, milestone_id)
   ├─ lp_learning_units                  FK document_id (self parent_id)
   ├─ lp_concepts                        FK document_id
   │  └─ lp_concept_relationships        FK document_id (secondary: source/target concept)
   ├─ lp_knowledge_graphs                FK document_id
   │  └─ lp_graph_nodes                  FK graph_id (secondary: unit_id, concept_id)
   │     └─ lp_graph_edges               FK graph_id (secondary: source/target node)
   └─ lp_annotations                     FK document_id
```

### Pipeline write ownership

| Pipeline | Writes |
|---|---|
| Document pipeline | `lp_documents`, `lp_learning_units`, `lp_annotations`, `lp_concepts`, `lp_knowledge_graphs`, `lp_study_plans`, `lp_pipeline_logs`; enqueues `lp_book_process` |
| Book pipeline | `lp_book_chapter/lesson/page/item`, `lp_document_images`; enqueues `lp_agent_process` |
| Agent pipeline | `lp_keywords/summaries/quiz_questions/practice_questions/agent_flashcards`, `lp_agent_lesson_progress/completions` |
| Reviewer | `lp_reviewer_run` -> `lp_reviewer_page_result` |

### Link types

- `FkLink(child_column, parent_column)` — a real DB FK.
- `ValueLink(child_column, parent_column, cast=...)` — logical FK, no DB
  constraint, or type mismatch (int vs uuid, uuid vs varchar).
- `PathLink(child_column, parent_column)` — string equality, e.g.
  `lp_documents.source = lp_document_process.abs_path`.

### Verified weak/absent FKs (orphan checks that actually find real gaps)

- `lp_book_process.document_id` VARCHAR(36) -> `lp_documents.id` (uuid) — no FK.
- `lp_agent_process.document_id` VARCHAR — no FK.
- `lp_document_images.document_id` — no FK by design.
- Agent output tables `lp_keywords/summaries/quiz_questions/practice_questions/
  agent_flashcards` — `document_id`/`lesson_id` VARCHAR, no FK.
  Verified: `lesson_id` references `lp_book_lesson.id` (NOT `lp_lessons.id`).
- `lp_agent_lesson_progress/completions` — `agent_process_id` int,
  `document_id`/`lesson_id` VARCHAR, no FKs.

### Multi-parent tables (diamond edges)

Every table has one **primary link** used to walk it (count/rows/null stats in
scope); **secondary links** only generate orphan checks.

| Table | Primary link | Secondary links |
|---|---|---|
| `lp_checkpoints` | `lp_milestones` (milestone_id) | `lp_study_plans` (study_plan_id) |
| `lp_lessons` | `lp_study_plans` (study_plan_id) | `lp_learning_units` (unit_id), `lp_milestones` (milestone_id) |
| `lp_concept_relationships` | `lp_concepts` (source_concept_id) | `lp_documents` (document_id), `lp_concepts` (target_concept_id) |
| `lp_graph_edges` | `lp_graph_nodes` (source_node_id) | `lp_knowledge_graphs` (graph_id), `lp_graph_nodes` (target_node_id) |
| `lp_graph_nodes` | `lp_knowledge_graphs` (graph_id) | `lp_learning_units` (unit_id), `lp_concepts` (concept_id) |
| `lp_reviewer_page_result` | `lp_reviewer_run` (reviewer_run_id) | `lp_documents` (lp_documents_id) |

## 4. Generated SQL layout — one reviewable file per table

Tables are graph **nodes**; links are the **edges**. Each node owns exactly one
SQL file (`sql/<block>/<table>.sql`, ~37 files total) containing sections
delimited by SQL-comment markers:

```
-- === global_count ===
-- === global_rows ===
-- === global_null_stats ===      (only when the table has required columns)
-- === gaps ===                   (only when the table has links)
-- === scoped_seed:<scope> ===    (block anchor tables)
-- === scoped_keys:<scope> ===    (key-source query for scoped tables)
-- === scoped_count:<scope> ===
-- === scoped_rows:<scope> ===
-- === scoped_null_stats:<scope> ===
```

`<scope>` is `course` or `document`. `global_*` sections run over the whole
table (`WHERE 1=1`); `scoped_*` sections restrict by primary keys. Gaps are
**global per-edge** orphan counts (integrity facts independent of scope),
UNION ALL'd per link.

No SQL is assembled at runtime beyond these generated sections; the walker
only binds key sets.

### Key plan (per scope)

Each table's in-scope key source is derived once by `build_key_plan()`:

| Source | Meaning | Key query |
|---|---|---|
| `SeedSource` | block anchor | `scoped_seed:<scope>` from the anchor predicate |
| `EmptySource` | anchor missing / `1=0` | no rows (`1=0`) |
| `UnrestrictedSource` | anchor is trivial-true (`1=1`) | behaves like global |
| `DownSource` | restricted by own FK | `child.fk IN (:parent_keys)` |
| `UpSource` | reached up through a restricted child | `JOIN child ... WHERE child.pk IN (:child_keys)` |

`DownSource`/`UpSource` tables get a `scoped_keys:<scope>` section;
`SeedSource`/`UnrestrictedSource` get a `scoped_seed:<scope>` section.
Count/rows/null-stats then restrict by `pk IN (:table_keys)`.

### Key adaptation

UUID-normalised value links (`link.parent_cast == "text"`) compare a dashed
VARCHAR child column against a uuid parent key. SQLite stores uuid columns
dash-less; PostgreSQL returns them dashed. `adapt_parent_keys()` normalises the
bound parent keys in Python before binding, so the generated SQL stays a plain
`IN (:parent_keys)` — clean and reviewable on either engine.

### Binary-safe rows

`lp_document_images.image_data` (LargeBinary) and other binary/JSON-blob
columns are excluded from `rows` sections by default. Reported as metadata +
counts. `report_table_page` returns row summaries, never raw blobs.

### Bounds and pagination

Bound key sets are chunked (`CHUNK_SIZE = 500`) to stay within engine IN-list
limits (SQLite 999, Postgres 32767). `report_table_page` keeps
LIMIT/OFFSET pagination; `rows()` collapses the offset when key sets exceed a
chunk.

## 5. Scope semantics

- `global` -> no predicate; every table counted over the whole table.
- `document` -> `ScopeResolver` resolves `lp_documents.id` via
  `lp_documents.source = lp_document_process.abs_path` first; legacy
  `documents.storage_path` + `stable_doc_id()` resolution kept as fallback;
  UUID document ids are a final fallback. Removes the CWD-fragile primary
  path.
- `course` -> legacy tables only for this pass: `courses` is the anchor and
  every `lp_*` table is out of scope (empty) because the pipeline block has no
  course anchor. `ScopeResolver` isolates resolution so a
  `course -> course_documents -> documents -> lp_documents` chain can be added
  later (triage from course point of view).

A missing anchor or trivial-false predicate yields an empty scope for the whole
block (all tables `1=0`); a trivial-true predicate yields an unrestricted scope
(tables behave global).

## 6. Blocks and function bundles

| Block | Tables |
|---|---|
| `pipeline` | `lp_document_process`, `lp_pipeline_logs`, `lp_documents`, `lp_book_process`, `lp_document_images`, `lp_reviewer_run`, `lp_reviewer_page_result` |
| `book` | `lp_book_chapter`, `lp_book_lesson`, `lp_book_page`, `lp_book_item`, `lp_agent_process` |
| `study_plan` | `lp_study_plans`, `lp_milestones`, `lp_lessons`, `lp_checkpoints`, `lp_learning_units` |
| `content` | `lp_concepts`, `lp_concept_relationships`, `lp_knowledge_graphs`, `lp_graph_nodes`, `lp_graph_edges`, `lp_annotations` |
| `agent_outputs` | `lp_keywords`, `lp_summaries`, `lp_quiz_questions`, `lp_practice_questions`, `lp_agent_flashcards`, `lp_agent_lesson_progress`, `lp_agent_lesson_completions` |
| `course_legacy` | `documents`, `courses`, `course_documents`, `units`, `sections`, `lessons`, `course_enrollments` |

Function bundles (outward facing):

- `study_plan` = pipeline + book + study_plan + content + agent_outputs
- `course` = course_legacy (+ lp via course resolution, later)
- `document` = all blocks
- `all` = all blocks

## 7. MCP surface

- Keep `db.report_all_entries`, `db.report_missing_entries`,
  `db.report_table_page` unchanged (backward compatible; triage agent/client
  untouched). `db.report_blocks` and `db.report_dependency_chain` round out
  the surface.
- `create_report_mcp_server()` calls `ensure_blocks()` on startup: generate →
  write `reporting/sql/**` → verify → fail fast. The marker
  (`_generated.txt`) stores a fingerprint of the registry + generator version,
  so stale on-disk SQL is regenerated instead of served.

## 8. Service contract (unchanged)

`TriageReportService` public methods and pydantic contracts stay identical:
`report_all_entries`, `report_missing_entries`, `report_table_page`,
`DatabaseEntriesReportPage`, `TableReport`, `MissingEntryTable`,
`ColumnNullStat`, `ForeignKeyGap`, `ReportScope`.

Deleted from the service: `_TABLES`, `_FK_SPECS`, `_REQUIRED_COLUMNS`,
`_EXPECTED_NON_EMPTY`, `_scope_sql`, `_foreign_key_gaps`,
`_required_column_stats`. Also deleted: `rp_generator.py`, `rp_executor.py`.

## 9. Tests

1. `tests/unit/test_report_registry.py` — graph integrity (acyclic, single
   primary parent, root-reachable); full `lp_*` table coverage.
2. `tests/unit/test_report_sql_builder.py` — deterministic one-file-per-table
   generation (37 files); generated tree verifies against the registry
   (`verify_blocks`); section parsing round-trips; key plans for
   document/course/global scopes; generated sections run against an in-memory
   SQLite mirror (ORM metadata + aiosqlite) with seeded rows → correct counts;
   orphan/rows/null templates validate; binary/JSON columns excluded.
3. `tests/unit/test_report_service_blocks.py` — block + bundle reports:
   orphan detection on weak-FK tables, missing-entry rules, pagination/cursor,
   document-scope resolution without CWD dependence, `lp_document_images`
   reported as metadata (no raw bytes).

## 10. Open items / later passes

- Course-scope resolution for `lp_*` tables
  (`course -> course_documents -> documents -> lp_documents`).
- Additional function bundles as triage focus expands.
- `lp_flashcards` / user-progress tables (user-facing, not study-plan
  creation).
