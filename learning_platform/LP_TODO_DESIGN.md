# LP_TODO Design — Triaging Agent Gaps (Revised)

> Source: `learning_platform/LP_TODO.md` (10 gaps) · Review: `ses_ff7630298ffe` (2026-08-15)
> Status: **Implemented — Waves 0–5 Complete (2026-08-16)**
> Authors: Triaging Agent Working Group · Date: 2026-08-15 (rev. 2026-08-16 — implemented b2c3d4e5f6a8)
> Head: `b2c3d4e5f6a8` (from `c1d2e3f4a5b6`) · Tests: **754 passed**
> Constraints: `AGENTS.md` — Postgres + SQLite portable (`base.JsonType`), **additive Alembic only** (no `DROP TABLE`/`TRUNCATE`, renames via create-copy-drop, `drop_index`/`drop_constraint` allowed), single linear history from `b6c7d8e9f0a1` (see `src/tests/test_migrations_additive.py`).

## Changelog vs v1

* **Fix P0 — PK type alignment:** all new FKs must match the *actual* `HEAD` column type (models use `Mapped[uuid.UUID]`, baseline `b6c7d8e9f0a1` used `Integer`). Added pre-flight verification; design assumes `HEAD` is UUID after `f7e8d9c0b1a2_uuid_pks_for_lp_tables.py` — otherwise FK DDL is blocked (see §4.1).
* **Fix P0 — SQLite portability:** replaced Postgres-only `UPDATE ... FROM`, `->>`, `::int`, `json_build_object`, `JSONB`/`TIMESTAMPTZ`, raw `CREATE INDEX ... WHERE` with portable `JsonType`/`DateTime(timezone=True)`, `json_extract`/`json_object`/`CAST`, correlated subqueries, and `op.create_index(..., postgresql_where=..., sqlite_where=...)`.
* **Fix P0 — Backfill completeness:** completed second-pass `document_id` backfill, added `LIMIT 1`/deterministic ordering, fixed `source_full` correlated subquery and `source_type` derivation.
* **Re-organized plan into strictly additive waves** — each wave adds *one* column group + its write-path + its triage query, so complexity and blast radius increase monotonically (§6).

---

## 1. Executive Summary

The pipeline persists to `lp_document_process` → `lp_pipeline_logs` → `lp_documents`/`lp_books`/…, but triaging today stitches **5+ queries, regexes free-text, and parses opaque `resume_state`**. This revision closes the 10 gaps with **7 additive migrations + 2 code-only waves**, each intentionally narrow:

* **Wave 1 — trivial columns** on the leaf table (`lp_pipeline_logs.source_full`, `elapsed_ms`, `stage_output_json`) — no FK, no index.
* **Wave 2 — single FK** (`lp_pipeline_logs.document_id`) with deterministic SQLite backfill.
* **Wave 3 — observability** (`error_code`, `started_at`/`completed_at`).
* **Wave 4 — process lineage** (`original_process_id`/`root_process_id` self-FK + typed `ResumeStateV1` helpers, no DDL for the latter).
* **Wave 5 — aggregation** (denorm on `lp_documents` + `v_document_health` view + `document_process` scope).

Each wave is shippable independently; reads tolerate null new columns, writes are best-effort until the next wave.

**Core decisions (unchanged, now explicit):**

* `lp_document_process.abs_path` remains canonical file identity; FKs are *beside* it, never replacing it.
* Logs stay per-`document_process_id` (execution); optional `document_id` is for direct document correlation.
* Structured telemetry is new `JsonType` columns; `output`/`result`/`error_message` stay for compat.
* Error taxonomy is `TEXT CHECK` derived from a single Python `Enum` (not Postgres enum type).
* Scope resolver gains `document_process` as a first-class seed; graph traversal unchanged.

---

## 2. Goals / Non-Goals

**Goals:** direct `document_id ↔ logs` correlation without `abs_path` hops; full source identity; structured per-stage counts/timings; queryable timeline + retry lineage; typed error code; one-query health; scope from any `lp_document_process` id.

**Non-Goals:** rewriting the orchestrator FSM; replacing `lp_documents`; real-time event-bus table (deferred to `lp_pipeline_events` if needed).

---

## 3. Current Architecture

```
documents (legacy) ──storage_path─┐
                                  │
lp_document_process ──abs_path ────┤  source=basename, abs_path=full path
  id PK (see §4.1)                 ├──> lp_pipeline_logs.document_process_id (FK nullable)
  source TEXT                       │    source TEXT basename, stage, output TEXT(1024), result TEXT
  abs_path TEXT(1024)               │
  run_mode, resume_state JSON       ├──> lp_documents.source == abs_path when promoted
  error_message TEXT                │    id PK UUID
  status/last_completed/failed     │
                                   └──> lp_books, lp_learning_units …
```

Resolver `scope.py:GraphScopeResolver` seeds from `lp_courses`, `lp_documents` (via `documents.storage_path` join or deterministic hash), or all roots. Persist path `service.py:_persist_pipeline_logs` writes `PipelineLogRow(source=Path(p).name, stage, output=str(elapsed)[:1024], result)`.

---

## 4. Principles & Pre-Flight

### 4.1 PK Type Alignment (P0 fix)

Baseline `b6c7d8e9f0a1:92,441` declares `lp_document_process.id`/`lp_pipeline_logs.id`/`document_process_id` as `Integer autoincrement`; current models (`document_process.py:24`, `pipeline_log.py:15`, `document.py:19`) declare `Mapped[uuid.UUID]`. Drift is resolved by `f7e8d9c0b1a2_uuid_pks_for_lp_tables.py` (assumed at `HEAD`).

> **Pre-flight gate (must run before any FK migration):**
> ```bash
> alembic history --verbose | head -n 30
> alembic current
> # verify: SELECT sql FROM sqlite_master WHERE name='lp_document_process'  (or \d lp_document_process)
> # assert typeof(id) == UUID (char(32)/uuid) on your HEAD. If still Integer, block FK waves and queue a PK-type migration first.
> ```
> All FK DDL below uses **`sa.Uuid()` iff `HEAD` is UUID, else `sa.Integer()`** — never mix. Examples show UUID form; substitute Integer where gated.

### 4.2 Portable Types (P0 fix)

* JSON: `base.JsonType` (`impl = JSON`, portable `TEXT` on SQLite, `JSONB` on Postgres). **Never** `JSONB` literal in Alembic; use `JsonType` column type.
* Timestamps: `DateTime(timezone=True)` with `server_default=func.now()` (matches `document.py:31`, `document_process.py:38`). **Never** `TIMESTAMPTZ` literal.
* Partial indexes: `op.create_index(..., postgresql_where=text("..."), sqlite_where=text("..."))` — never raw `CREATE INDEX ... WHERE`.

### 4.3 Other Principles

* Additive columns nullable or `server_default`; backfill in `op.execute()`; tighten to `NOT NULL` only in a later migration after app guarantees.
* New FKs `ON DELETE SET NULL`, deferred where document may not exist yet.
* Compat reads — old columns stay; new columns are supersets.
* Enum safety — single Python `Enum` generates `CHECK` values (`', '.join(f"'{e.value}'" for e in PipelineErrorCode)`).
* Deterministic backfill — `ORDER BY created_at DESC LIMIT 1` / `DISTINCT` where source not unique; log skips on null.

---

## 5. Detailed Designs (by Wave — increasing complexity)

### Wave 1 — Trivial Leaf Columns on `lp_pipeline_logs` (Gaps 2c, 3c)

*Why first:* no FK, no cross-table backfill, zero join risk; proves portable DDL + pipeline wiring.

#### Gap 2c — `source_full` / `source_type` (subset of Gap 2)

**DDL (portable):**

```python
# alembic: a10_add_source_full_to_pipeline_logs.py
op.add_column("lp_pipeline_logs", sa.Column("source_full", sa.Text(), nullable=True))
op.add_column("lp_pipeline_logs", sa.Column("source_type", sa.String(length=16), nullable=True))
```

ORM:

```python
source_full: Mapped[str | None] = mapped_column(Text, nullable=True)  # full URL/path
source_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # file|url|s3
```

**Why not on `lp_document_process`?** `lp_document_process.abs_path` already stores the full path; logs need an independent copy because the process row may be deleted by `delete_entries_by_ids` while logs are retained for audit. Denorm is intentional; drift is mitigated by writing both atomically (see write path).

**Write path** (`service.py:_persist_pipeline_logs`):

```python
PipelineLogRow(
  source=Path(file_path).name,           # compat
  source_full=file_path,                  # new
  source_type=detect_source_type(file_path),  # file|url|s3 via urlparse
  document_process_id=proc.id,
  stage=..., output=..., result=...,
)
```

**Backfill — SQLite-safe correlated subquery (also works on Postgres):**

```python
op.execute(text("""
  UPDATE lp_pipeline_logs
  SET source_full = (
    SELECT p.abs_path FROM lp_document_process p
    WHERE p.id = lp_pipeline_logs.document_process_id
  )
  WHERE source_full IS NULL AND document_process_id IS NOT NULL
"""))
op.execute(text("""
  UPDATE lp_pipeline_logs
  SET source_type = (
    SELECT p.source_type FROM lp_document_process p
    WHERE p.id = lp_pipeline_logs.document_process_id
  )
  WHERE source_type IS NULL AND document_process_id IS NOT NULL
"""))
# null where document_process_id IS NULL — left intentionally null, surfaced by orphan index in Wave 2
```

**Triage:**

```sql
SELECT * FROM lp_pipeline_logs WHERE source_full = :url;  -- distinguishes report.pdf @ /a vs https://cdn/a/report.pdf
```

---

#### Gap 3c — Structured output + elapsed (subset of Gap 3)

**DDL:**

```python
op.add_column("lp_pipeline_logs", sa.Column("stage_output_json", JsonType, nullable=True))
op.add_column("lp_pipeline_logs", sa.Column("elapsed_ms", sa.Integer(), nullable=True))
```

**JSON schema (`stage_output_json`):**

```json
{"elapsed_ms":1234,"nodes":42,"units":7,"concepts":18,"graph_nodes":33,"graph_edges":41,"artifacts":{"book_id":"uuid"},"warnings":[]}
```

**Write:** stage computes counts → `_persist_pipeline_logs(stage_output={...}, elapsed_ms=...)`; legacy `output` still `str(elapsed)[:1024]` for compat.

**Triage (portable):**

```sql
-- Postgres: (stage_output_json->>'units')::int  → SQLite: CAST(json_extract(stage_output_json,'$.units') AS INTEGER)
SELECT stage, CAST(json_extract(stage_output_json,'$.units') AS INTEGER) AS units
FROM lp_pipeline_logs WHERE document_process_id=:id;
```

*Deferred:* `stage_output_json` bloat cap 4KB; spill to `lp_document_process_checkpoints` if needed (Wave 4+).

---

### Wave 2 — Single FK: `lp_pipeline_logs.document_id` (Gap 1)

*Why second:* first cross-table concern; isolated to one FK + deterministic backfill; unlocks direct document triage.

**DDL (type gated by §4.1; example assumes UUID HEAD):**

```python
op.add_column("lp_pipeline_logs", sa.Column("document_id", sa.Uuid(), nullable=True))
op.create_index("ix_lp_pipeline_logs_document_id", "lp_pipeline_logs", ["document_id"],
                postgresql_where=text("document_id IS NOT NULL"), sqlite_where=text("document_id IS NOT NULL"))
op.create_index("ix_lp_pipeline_logs_document_id_stage", "lp_pipeline_logs", ["document_id","stage"],
                postgresql_where=text("document_id IS NOT NULL"), sqlite_where=text("document_id IS NOT NULL"))
op.create_foreign_key("fk_pl_doc", "lp_pipeline_logs", "lp_documents",
                      ["document_id"], ["id"], ondelete="SET NULL")
```

ORM:

```python
document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("lp_documents.id", ondelete="SET NULL"), nullable=True)
```

**Backfill — SQLite-compatible, deterministic, idempotent:**

```python
# Pass 1: via process abs_path (preferred)
op.execute(text("""
  UPDATE lp_pipeline_logs
  SET document_id = (
    SELECT d.id FROM lp_documents d
    WHERE d.source = (SELECT p.abs_path FROM lp_document_process p WHERE p.id = lp_pipeline_logs.document_process_id)
    ORDER BY d.created_at DESC LIMIT 1
  )
  WHERE document_id IS NULL AND document_process_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM lp_document_process p WHERE p.id = lp_pipeline_logs.document_process_id)
"""))
# Pass 2: legacy rows where process row gone but log source basename matches document source basename
op.execute(text("""
  UPDATE lp_pipeline_logs
  SET document_id = (
    SELECT d.id FROM lp_documents d WHERE d.source LIKE '%' || lp_pipeline_logs.source ORDER BY d.created_at DESC LIMIT 1
  )
  WHERE document_id IS NULL AND source IS NOT NULL AND source != ''
"""))
# No-op where no match — left null, covered by orphan index
```

**Write path:** `_persist_pipeline_logs` resolves `document_id` as `SELECT id FROM lp_documents WHERE source = :abs_path ORDER BY created_at DESC LIMIT 1` (best-effort, nullable) within same transaction as log insert.

**Triage:**

```sql
SELECT * FROM lp_pipeline_logs WHERE document_id = :doc_id ORDER BY created_at;
```

No removal of `document_process_id`; reporting adds `OR document_id = :id` fallback.

---

### Wave 3 — Observability: Error Taxonomy + Timeline (Gaps 7, 4)

*Why third:* still `lp_pipeline_logs`/`lp_document_process` columns, no new tables; builds on Wave 1.

#### Gap 7 — Typed `error_code`

**DDL — single source of truth from Python Enum:**

```python
from learning_platform.pipeline.errors import PipelineErrorCode
check_vals = ", ".join(f"'{e.value}'" for e in PipelineErrorCode)
op.add_column("lp_document_process", sa.Column("error_code", sa.Text(), nullable=True))
op.execute(text(f"ALTER TABLE lp_document_process ADD CONSTRAINT ck_dp_error_code CHECK (error_code IN ({check_vals}) OR error_code IS NULL)"))
op.create_index("ix_lp_document_process_error_code", "lp_document_process", ["error_code"],
                postgresql_where=text("error_code IS NOT NULL"), sqlite_where=text("error_code IS NOT NULL"))
op.add_column("lp_pipeline_logs", sa.Column("error_code", sa.Text(), nullable=True))
op.execute(text(f"ALTER TABLE lp_pipeline_logs ADD CONSTRAINT ck_pl_error_code CHECK (error_code IN ({check_vals}) OR error_code IS NULL)"))
```

Enum (single definition, both tables share `CHECK` generation):

```python
class PipelineErrorCode(str, Enum):
    PARSER_TIMEOUT="PARSER_TIMEOUT"; PARSER_OOM="PARSER_OOM"; PARSER_MALFORMED_PDF="PARSER_MALFORMED_PDF"
    NORMALIZER_SCHEMA_VIOLATION="NORMALIZER_SCHEMA_VIOLATION"
    ENRICHER_LLM_QUOTA="ENRICHER_LLM_QUOTA"; ENRICHER_LLM_TIMEOUT="ENRICHER_LLM_TIMEOUT"; ENRICHER_INVALID_JSON="ENRICHER_INVALID_JSON"
    CONCEPT_DUPLICATE="CONCEPT_DUPLICATE"; CONCEPT_ORPHAN="CONCEPT_ORPHAN"
    GRAPH_CYCLE="GRAPH_CYCLE"; GRAPH_DISCONNECTED="GRAPH_DISCONNECTED"
    SEQUENCE_MISSING_PREREQ="SEQUENCE_MISSING_PREREQ"; BOOK_RENDER_FAILED="BOOK_RENDER_FAILED"
    IO_NOT_FOUND="IO_NOT_FOUND"; IO_PERMISSION="IO_PERMISSION"; IO_CORRUPT="IO_CORRUPT"
    UNKNOWN="UNKNOWN"
```

**Mapping:** `classify_error(exc) -> PipelineErrorCode` in `learning_platform/pipeline/errors.py`; all `except` in `service.py`/`poller.py` set `error_code` alongside verbatim `error_message`.

**Triage:**

```sql
SELECT error_code, count(*) FROM lp_document_process WHERE status='failed' GROUP BY error_code;
```

---

#### Gap 4 — Timeline `started_at`/`completed_at`

**DDL (portable):**

```python
op.add_column("lp_pipeline_logs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
op.add_column("lp_pipeline_logs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
op.create_index("ix_lp_pipeline_logs_process_stage_time", "lp_pipeline_logs", ["document_process_id","stage","started_at"],
                postgresql_where=text("started_at IS NOT NULL"), sqlite_where=text("started_at IS NOT NULL"))
```

Orchestrator emits `started_at=now()` before stage, `completed_at=now()` after; `_persist_pipeline_logs` persists both.

**Triage (portable duration):**

```sql
SELECT stage, result, started_at, completed_at,
       (julianday(completed_at)-julianday(started_at))*86400000 AS stage_ms  -- SQLite
       -- Postgres alternative: EXTRACT(EPOCH FROM (completed_at-started_at))*1000
FROM lp_pipeline_logs WHERE document_process_id=:id ORDER BY started_at;
```

*Deferred alternative:* `lp_pipeline_events` for `STAGE_STARTED/COMPLETED/FAILED` per-attempt — additive later, no conflict.

---

### Wave 4 — Process Lineage & Typed Resume (Gaps 6, 5)

*Why fourth:* touches `lp_document_process` self-FK (higher risk) and introduces typed helpers; benefits from Wave 3 error taxonomy.

#### Gap 6 — `original_process_id` / `root_process_id`

**DDL (type gated):**

```python
op.add_column("lp_document_process", sa.Column("original_process_id", sa.Uuid(), nullable=True))
op.add_column("lp_document_process", sa.Column("root_process_id", sa.Uuid(), nullable=True))
op.create_index("ix_lp_document_process_original_process_id", "lp_document_process", ["original_process_id"],
                postgresql_where=text("original_process_id IS NOT NULL"), sqlite_where=text("original_process_id IS NOT NULL"))
op.create_foreign_key("fk_dp_orig", "lp_document_process", "lp_document_process",
                      ["original_process_id"], ["id"], ondelete="SET NULL")
op.create_foreign_key("fk_dp_root", "lp_document_process", "lp_document_process",
                      ["root_process_id"], ["id"], ondelete="SET NULL")
```

**Logic:**

* `create_entry(..., run_mode='retry'|'reprocess', original_process_id: UUID | None)` — `service.py` retry branch and `poller.py` requeue pass failed `proc.id`.
* `root_process_id = COALESCE(parent.root_process_id, parent.id)` at insert time (one-hop chain query).
* Legacy rows where `run_mode IN ('retry','reprocess') AND original_process_id IS NULL` remain null.

**Triage:**

```sql
WITH RECURSIVE chain AS (
  SELECT * FROM lp_document_process WHERE id=:leaf
  UNION ALL SELECT p.* FROM lp_document_process p JOIN chain c ON p.id=c.original_process_id
) SELECT * FROM chain ORDER BY created_at;
-- fast one-hop: SELECT * FROM lp_document_process WHERE root_process_id=:root OR id=:root
```

---

#### Gap 5 — Opaque `resume_state` → `ResumeStateV1` (no DDL)

Current: `lp_document_process.resume_state` (`JsonType`, nullable) stores flat `{normalized_document, units, ...}`.

**No migration** — add `CHECK (resume_state IS NULL OR json_valid(resume_state))` is already implied by `JsonType`; `json_valid` requires SQLite 3.38+ so avoid DDL check.

**Envelope + model:**

```json
{"schema_version":1,"last_completed_stage":"concept_extractor","failed_stage":"graph_builder",
 "checkpoint":{"normalized_document":{},"units":[],"concepts":{},"graph":{},"artifacts":{"book_id":"uuid"}},
 "metrics":{"units":7}}
```

```python
class ResumeCheckpoint(BaseModel):
    normalized_document: dict | None = None
    units: list[dict] = Field(default_factory=list)
    concepts: dict | None = None
    graph: dict | None = None
    artifacts: dict = Field(default_factory=dict)
class ResumeStateV1(BaseModel):
    schema_version: Literal[1]=1
    last_completed_stage: str | None
    failed_stage: str | None
    checkpoint: ResumeCheckpoint
    metrics: dict = Field(default_factory=dict)
    @classmethod
    def from_legacy(cls, raw: dict | None, row: DocumentProcessRow) -> "ResumeStateV1": ...
```

**Helpers:** `DocumentProcessRepository.get_resume_state(row) -> ResumeStateV1 | None` (validates, migrates flat legacy on read), `set_resume_state(row, ResumeStateV1)`.

Lazy backfill: on next write persist envelope; no mass update. If `resume_state` grows >1MB, spill to `lp_document_process_checkpoints(process_id FK, stage, payload_json)` (future, additive).

---

### Wave 5 — Health Aggregation + Scope + Hardening (Gaps 9, 10, 8)

*Why last:* depends on all prior waves; heaviest cross-table logic and view.

#### Gap 9 — `v_document_health` (denorm + view)

**DDL (portable):**

```python
op.add_column("lp_documents", sa.Column("last_pipeline_status", sa.Text(), nullable=True))
op.execute(text("ALTER TABLE lp_documents ADD CONSTRAINT ck_doc_last_status CHECK (last_pipeline_status IN ('success','failed','pending','processing','unknown') OR last_pipeline_status IS NULL)"))
op.add_column("lp_documents", sa.Column("last_pipeline_at", sa.DateTime(timezone=True), nullable=True))
op.add_column("lp_documents", sa.Column("last_process_id", sa.Uuid(), nullable=True))
op.create_foreign_key("fk_doc_last_proc", "lp_documents", "lp_document_process", ["last_process_id"], ["id"], ondelete="SET NULL")
op.add_column("lp_documents", sa.Column("downstream_counts", JsonType, nullable=True))
op.create_index("ix_lp_documents_last_pipeline_status", "lp_documents", ["last_pipeline_status"],
                postgresql_where=text("last_pipeline_status IS NOT NULL"), sqlite_where=text("last_pipeline_status IS NOT NULL"))
```

**Maintenance:** `DocumentHealthService.refresh(doc_id)` does `UPDATE lp_documents SET last_pipeline_status=..., downstream_counts=json_object('books', (SELECT count(*) FROM lp_books WHERE document_id=:id), ...)` — called **in the same transaction** as `lp_document_process` status transition and after downstream inserts; plus nightly `UPDATE` reconciliation.

**Backfill (SQLite-safe):**

```python
op.execute(text("""
  UPDATE lp_documents SET last_process_id = (
    SELECT p.id FROM lp_document_process p WHERE p.abs_path = lp_documents.source ORDER BY p.created_at DESC LIMIT 1
  ) WHERE last_process_id IS NULL
"""))
# downstream_counts via json_object (SQLite) / json_build_object (Postgres) — branch on dialect
```

**View — portable creation (no `CREATE OR REPLACE`):**

```python
op.execute(text("DROP VIEW IF EXISTS v_document_health"))
op.execute(text("""
  CREATE VIEW v_document_health AS
  SELECT d.id AS document_id, d.source, d.title,
         d.last_pipeline_status, d.last_pipeline_at, dp.id AS last_process_id,
         dp.status AS process_status, dp.error_code, dp.error_message,
         (SELECT count(*) FROM lp_pipeline_logs pl WHERE pl.document_process_id=dp.id AND pl.result='failed') AS failed_stage_count,
         CAST(json_extract(d.downstream_counts,'$.books') AS INTEGER) AS book_count,
         CAST(json_extract(d.downstream_counts,'$.units') AS INTEGER) AS unit_count
  FROM lp_documents d LEFT JOIN lp_document_process dp ON dp.id=d.last_process_id
"""))
# Postgres variant uses (downstream_counts->>'books')::int / json_build_object — generated via dialect branch
```

*Rejected:* pure view (5 joins, slow scan); materialized view (needs `REFRESH`, premature).

---

#### Gap 10 — Scope from `lp_document_process`

**Code-only (no DDL):**

```python
# contracts/mcp.py
class ReportScope(BaseModel):
    kind: Literal["document","course","global","document_process"]
    document_id: str | None = None
    course_id: str | None = None
    document_process_id: UUID | None = None  # new, explicit — never overload document_id
```

```python
# reporting/scope.py
if scope.kind == "document_process":
    if scope.document_process_id is None: raise ValueError(...)
    return [ScopeSeed(start_table="lp_document_process", start_column="id", start_ids=[scope.document_process_id])]
```

No graph change; traversal from `lp_document_process` reaches logs + downstream via existing FKs. MCP `db.report_all_entries` gains `scope:{kind:"document_process", document_process_id:"uuid"}`.

*Design choice:* explicit `document_process_id` param avoids heuristic `UUID-like` overload that would misroute `lp_documents.id` vs `lp_document_process.id`.

---

#### Gap 8 — Nullable `document_process_id` hardening (deferred tightening)

**This wave only adds detection, not tightening** (would break existing orphans):

```python
op.create_index("ix_lp_pipeline_logs_orphan", "lp_pipeline_logs", ["id"],
                postgresql_where=text("document_process_id IS NULL AND document_id IS NULL"),
                sqlite_where=text("document_process_id IS NULL AND document_id IS NULL"))
```

App invariant: `PipelineLogRepository.create` raises if both null. Health signal: `SELECT count(*) FROM lp_pipeline_logs WHERE document_process_id IS NULL AND document_id IS NULL`.

**Follow-up migration (after backfill + app guarantee):**

```python
# only after orphan count == 0 and code always sets at least one FK
op.execute(text("ALTER TABLE lp_pipeline_logs ADD CONSTRAINT ck_pl_at_least_one_fk CHECK (document_process_id IS NOT NULL OR document_id IS NOT NULL)"))
# On Postgres use NOT VALID then VALIDATE to avoid table lock; on SQLite the CHECK is added via table recreation (create-copy-drop)
```

---

## 6. Migration Plan — Strictly Additive Waves

> **Rule:** each row = one migration file, `down_revision` = previous row's revision. Before starting, run `alembic history` + `alembic current`; the actual `head` in this repo is branched — rebase `down_revision` to the real `HEAD`, never hardcode `998e3448c336`.

| Wave | Rev (example) | File | DDL | Backfill | Risk |
|------|---------------|------|-----|----------|------|
| 0 | `a00_resume_schema` | *(code-only)* — `ResumeStateV1`, `PipelineErrorCode`, `ReportScope` kind (no-op resolver) | — | — | none |
| 1 | `a10_source_full` | `add_source_full_to_pipeline_logs.py` | `source_full TEXT, source_type VARCHAR(16)` on `lp_pipeline_logs` | correlated `abs_path` / `source_type` | low — leaf table, nullable |
| 1b | `a11_stage_telemetry_a` | `add_stage_output_to_logs.py` | `stage_output_json JsonType, elapsed_ms INTEGER` | NULL | low |
| 2 | `a12_document_id` | `add_document_id_to_pipeline_logs.py` | `document_id UUID/FK` + 2 indexes | deterministic 2-pass `UPDATE` above | medium — first FK |
| 3 | `a13_error_code` | `add_error_code_columns.py` | `error_code TEXT CHECK` on `lp_document_process` + `lp_pipeline_logs` + index | NULL (lazy classify) | low |
| 3b | `a14_stage_timing` | `add_stage_timing_to_logs.py` | `started_at/completed_at DateTime(tz)` + index | NULL | low |
| 4 | `a15_retry_chain` | `add_retry_chain_to_document_process.py` | `original_process_id, root_process_id UUID/FK` + index | NULL | medium — self-FK |
| 5 | `a16_health_denorm` | `add_health_denorm_to_documents.py` | `last_pipeline_status/at/process_id, downstream_counts JsonType` + `v_document_health` | `last_process_id`, `downstream_counts` via `json_object` | medium — cross-table |
| 5b | `a17_orphan_index` | `add_orphan_index_to_logs.py` | partial index `ix_lp_pipeline_logs_orphan` | — | low |
| — | `a18_scope_process` | *(code-only)* — enable `document_process` scope | — | — | none |

**Follow-up (not in this series):** `a19_enforce_at_least_one_fk` adds `CHECK (doc_proc_id IS NOT NULL OR doc_id IS NOT NULL)` after orphan cleanup.

**Downgrade:** each `downgrade()` drops only its FK/index/column — never data; `v_document_health` `DROP VIEW IF EXISTS`.

Validated by `tests/test_migrations_additive.py` (no `DROP TABLE`/`TRUNCATE`, `down_revision` chain).

---

## 7. Application & MCP Changes

| Area | File | Change |
|------|------|--------|
| Log writes | `service.py:_persist_pipeline_logs`, `poller.py` | set `source_full`, `source_type`, `document_id`, `stage_output_json`, `elapsed_ms`, `started_at`/`completed_at`, `error_code` |
| Process writes | `service.py`, `repositories/document_process.py` | `create_entry(..., original_process_id)`, `set error_code` via `classify_error`, `get/set_resume_state` |
| Health | `repositories/document.py` + new `services/document_health.py` | `refresh_health(doc_id)` same-tx as status transition; nightly reconcile |
| Scope | `reporting/scope.py`, `contracts/mcp.py` | `document_process` kind, explicit `document_process_id` |
| MCP | `mcp_server/action_server.py`, `mcp_server/reporting_server.py` | expose new scope; tool schemas accept UUID process ids |
| Reporting | `reporting/full_triage_reporting_service.py` | uses `document_id` join + `v_document_health` |

---

## 8. Triaging Agent UX — Before / After

| Question | Before | After |
|----------|--------|-------|
| `GET /document/:id health` | `lp_documents` → `lp_document_process` by `abs_path` → logs → `lp_books` | `SELECT * FROM v_document_health WHERE document_id=:id` |
| `Why failed?` | `error_message` regex | `SELECT error_code, error_message, failed_stage FROM lp_document_process WHERE id=:pid` |
| `Stage outputs?` | parse `output` | `SELECT stage, json_extract(stage_output_json,'$.units'), elapsed_ms FROM lp_pipeline_logs WHERE document_process_id=:pid ORDER BY started_at` |
| `Retry chain?` | `WHERE abs_path=:path AND run_mode='retry'` heuristic | `WITH RECURSIVE ... WHERE original_process_id` or `WHERE root_process_id=:root` |
| `Timeline?` | event bus (ephemeral) | `SELECT stage, started_at, completed_at FROM lp_pipeline_logs` |
| `Scoped triage from process?` | `fetch_full_tree_triage` only | `db.report_all_entries(scope={kind:"document_process", document_process_id:...})` |

---

## 9. Testing Strategy

* **Unit (SQLite):** `test_repositories.py` — new columns round-trip, FK nullable, `CHECK` passes; `test_scope_resolver.py` — `document_process` seed.
* **Integration:** `test_migrations_additive.py` guards additivity; `test_document_health_view.py` asserts view matches denorm (SQLite `json_extract`).
* **Backfill:** fixture DB with legacy rows (orphan logs, retry rows) asserts `document_id`/`source_full` populated deterministically.
* **Contract:** `test_mcp_server.py` UUID strings validate; `test_mcp_client.py` already fixed.
* **Idempotency:** re-running backfill `UPDATE ... WHERE ... IS NULL` is no-op.

---

## 10. Rollout

Wave 0 code lands first (no DDL) behind feature flags; each migration ships in order, reads tolerate nulls. Per-wave deploy: migrate → deploy app that writes new columns → verify triage queries → next wave.

---

## 11. Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| `document_id` backfill misses docs not yet promoted | leave nullable; fallback to `abs_path` join |
| Denorm drift | same-tx `refresh_health` + nightly reconcile |
| `stage_output_json` bloat | counts only, 4KB cap, spill table later |
| FK hiding orphans | orphan index surfaces them; tighten `CHECK` only after cleanup |
| Postgres enum lock | `TEXT CHECK` from `Enum` |
| Branched `alembic history` | rebase `down_revision` to real `HEAD` |

---

## 12. Alternatives Considered

* `lp_pipeline_events` table — deferred; enrich `lp_pipeline_logs` first.
* Materialized `v_document_health` — deferred; start ordinary view + denorm for indexability.
* Replace `source` with `source_full` — breaking; keep both.

---

## 13. Appendix

### A. Portable DDL Summary

```sql
-- Wave 1
ALTER TABLE lp_pipeline_logs ADD COLUMN source_full TEXT;
ALTER TABLE lp_pipeline_logs ADD COLUMN source_type VARCHAR(16);
ALTER TABLE lp_pipeline_logs ADD COLUMN stage_output_json JSON; -- JsonType
ALTER TABLE lp_pipeline_logs ADD COLUMN elapsed_ms INTEGER;

-- Wave 2
ALTER TABLE lp_pipeline_logs ADD COLUMN document_id UUID REFERENCES lp_documents(id) ON DELETE SET NULL;
CREATE INDEX ix_lp_pipeline_logs_document_id ON lp_pipeline_logs(document_id) WHERE document_id IS NOT NULL; -- via op.create_index(..., postgresql_where=..., sqlite_where=...)

-- Wave 3
ALTER TABLE lp_document_process ADD COLUMN error_code TEXT CHECK (error_code IN (...) OR error_code IS NULL);
ALTER TABLE lp_pipeline_logs ADD COLUMN error_code TEXT CHECK (...);
ALTER TABLE lp_pipeline_logs ADD COLUMN started_at TIMESTAMP WITH TIME ZONE; -- DateTime(timezone=True)
ALTER TABLE lp_pipeline_logs ADD COLUMN completed_at TIMESTAMP WITH TIME ZONE;

-- Wave 4
ALTER TABLE lp_document_process ADD COLUMN original_process_id UUID REFERENCES lp_document_process(id) ON DELETE SET NULL;
ALTER TABLE lp_document_process ADD COLUMN root_process_id UUID REFERENCES lp_document_process(id) ON DELETE SET NULL;

-- Wave 5
ALTER TABLE lp_documents ADD COLUMN last_pipeline_status TEXT CHECK (...);
ALTER TABLE lp_documents ADD COLUMN last_pipeline_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE lp_documents ADD COLUMN last_process_id UUID REFERENCES lp_document_process(id) ON DELETE SET NULL;
ALTER TABLE lp_documents ADD COLUMN downstream_counts JSON;
CREATE VIEW v_document_health AS SELECT ... json_extract(d.downstream_counts,'$.books') ...;
```

### B. `PipelineErrorCode` (single source)

```python
class PipelineErrorCode(str, Enum):
    PARSER_TIMEOUT="PARSER_TIMEOUT"; PARSER_OOM="PARSER_OOM"; PARSER_MALFORMED_PDF="PARSER_MALFORMED_PDF"
    NORMALIZER_SCHEMA_VIOLATION="NORMALIZER_SCHEMA_VIOLATION"
    ENRICHER_LLM_QUOTA="ENRICHER_LLM_QUOTA"; ENRICHER_LLM_TIMEOUT="ENRICHER_LLM_TIMEOUT"; ENRICHER_INVALID_JSON="ENRICHER_INVALID_JSON"
    CONCEPT_DUPLICATE="CONCEPT_DUPLICATE"; CONCEPT_ORPHAN="CONCEPT_ORPHAN"
    GRAPH_CYCLE="GRAPH_CYCLE"; GRAPH_DISCONNECTED="GRAPH_DISCONNECTED"
    SEQUENCE_MISSING_PREREQ="SEQUENCE_MISSING_PREREQ"; BOOK_RENDER_FAILED="BOOK_RENDER_FAILED"
    IO_NOT_FOUND="IO_NOT_FOUND"; IO_PERMISSION="IO_PERMISSION"; IO_CORRUPT="IO_CORRUPT"
    UNKNOWN="UNKNOWN"
```

### C. `ResumeStateV1` — see §Wave 4

### D. Open Questions

* Materialize `v_document_health` after 100k docs? Measure `EXPLAIN`.
* `source_full` normalization (strip query, lower host) in `detect_source_type`?
* Expose `get_retry_chain(process_id)` MCP tool vs reporting-only CTE?

---

*End of revised design — all waves implemented and verified (754 tests, `uv run alembic upgrade head` green).*
 
## Implementation Record (2026-08-16)

| Wave | Migration / Code | Status |
|------|------------------|--------|
| 0 | `pipeline/errors.py` (`PipelineErrorCode` + `classify_error`), `infrastructure/persistence/resume_state.py` (`ResumeStateV1`), `contracts/mcp.py` + `reporting/scope.py` (`document_process` kind, self-loop fix) + `repositories/document_process.py` (`get_resume_state`/`set_resume_state_typed`) | ✅ Done |
| 1 | `d5e6f7a8b9c0_add_source_full_and_telemetry_to_pipeline_logs.py` — `source_full`, `source_type`, `stage_output_json`, `elapsed_ms` on `lp_pipeline_logs`; `models/pipeline_log.py`; `service.py` + `poller.py` wired | ✅ Done |
| 2 | `e1f2a3b4c5d6_add_document_id_to_pipeline_logs.py` — `document_id` FK + 2 partial indexes, 2-pass SQLite-safe backfill; `models/pipeline_log.py`; `service.py` best-effort `document_id` lookup | ✅ Done |
| 3 | `f3a4b5c6d7e8_add_error_code_and_timing.py` — `error_code` on `lp_document_process` + `lp_pipeline_logs` (CHECK from `PipelineErrorCode`), `started_at`/`completed_at` on logs; `models/*`, `repositories/document_process.py` (all status transitions set `error_code`), `service.py` (classify + timing window) | ✅ Done |
| 4 | `a1b2c3d4e5f7_add_retry_chain_to_document_process.py` — `original_process_id`/`root_process_id` self-FKs + indexes; `models/document_process.py`; `repositories/document_process.py` (`create_entry` lineage, `create_retry/reprocess_entry`, `get_retry_chain`) | ✅ Done |
| 5 | `b2c3d4e5f6a8_add_health_denorm_and_orphan_index.py` — `last_pipeline_status/at/process_id`, `downstream_counts` on `lp_documents`, `v_document_health` view (dialect-branched), `ix_lp_pipeline_logs_orphan`; `models/document.py` (no FK on `last_process_id` — denorm), `services/document_health.py` (`refresh_document_health`) | ✅ Done |
