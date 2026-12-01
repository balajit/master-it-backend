# Remaining closure plan — commit dea07e0

**Base:** `dea07e088d834f01464e786e6f2894cde052305b`  
**Scope:** Close the remaining mastery, replay, ledger, API, provisioning, and test-contract gaps. Do not treat the current implementation as complete.

## Confirmed implementation gaps

- `record_verified_attempt()` inserts an attempt independently of typed progress updates; there is no idempotency key or atomic evidence/projection transaction.
- Assessment routes write typed progress after recording evidence. The mastery-policy table is not yet the authoritative policy-driven projection.
- Practice submit calculates a percentage passing threshold for the attempt, but later derives the progress `passed` flag by comparing percentage score to `required_correct` (a count).
- `assessment_attempts` has no replay/idempotency constraint or assignment/policy linkage.
- `provisioning_attempts` exists, but `update_course_provisioning()` does not increment it.
- `_create_lp_course()` catches and suppresses exceptions; the retry endpoint can mark provisioning ready after a failed mirror operation.
- `GET /api/courses/{course_id}/study-plan` returns Book-shaped content. The backend contract still needs a separately named/versioned StudyPlan sequence API.
- Typed activity progress and immutable assessment attempts are separate stores; their source-of-truth/projection relationship and legacy migration are not yet closed.

## Required workstreams

### 1. Verified-evidence mastery projection

- Make mastery a deterministic server-side projection from verified evidence and an explicitly selected, versioned mastery policy.
- Fix practice threshold units: compare percentage to percentage, or count to count; never mix them.
- Use the same policy decision for attempt `passed`, progress status, mastery, and API response.
- Define lesson completion evidence explicitly; do not let client status/timestamps establish completion.
- Link each projection to the assessment/content version and policy version used.
- Do not claim objective-level mastery without an explicit objective-to-assessment mapping.
- Provide a deterministic rebuild/reconciliation command or service for one learner, one assignment, and a whole course.

### 2. Replay protection and atomic submission

- Add a client-generated idempotency key to practice and quiz submissions, scoped to authenticated learner and assessment/version; enforce uniqueness in the database.
- Same key + same request returns the original attempt/result without a second attempt or progress mutation. Same key + different request returns a conflict.
- Handle concurrent duplicate submissions safely with a database constraint and transaction, not a read-before-write check alone.
- Persist verified attempt and update/recompute its progress projection in one transaction or through a durable transactional outbox.
- Reject stale/unknown assessment versions. Bind attempts to the student's active plan assignment where applicable.
- Test retries after timeout, concurrent duplicates, changed payload with reused key, stale versions, and partial transaction failures.

### 3. Canonical ledger and legacy migration

- Decide and document one source of truth. Prefer immutable verified activity evidence as the write-side record and typed progress as a rebuildable compatibility/read projection; explicitly account for lesson activity that is not an assessment attempt.
- Treat generic `student_progress` as legacy; no new writes. Identify every remaining reader/writer before migration.
- Build an additive, resumable migration/backfill with stable identity mapping, per-row outcomes, counts, and reconciliation checks. Do not silently discard or fabricate evidence.
- Dual-read/compare only during a bounded migration phase; avoid indefinite dual writes.
- Preserve existing API response shapes through projections/adapters until clients migrate.
- Provide rollback/repair instructions and prove idempotent reruns.

### 4. Complete API contract separation

- Keep Book navigation/content (Chapter → Lesson → Page → Item) distinct from LP StudyPlan sequence (LearningUnits, objectives, prerequisites, milestones/checkpoints, version).
- Add explicitly named backend routes and response schemas for each contract; expose LP StudyPlan identity and immutable version.
- Keep the old Book-shaped `/api/courses/{course_id}/study-plan` route as a documented deprecated compatibility alias if required; do not silently change its payload.
- Enforce course access/enrollment policy consistently on both contracts.
- Add OpenAPI contract tests proving the response types and semantics are distinct.

### 5. Durable provisioning and retry accounting

- Let LP provisioning errors propagate to the orchestration layer; never swallow them inside `_create_lp_course()`.
- Increment attempt count atomically when an actual attempt is claimed. Define concurrency behavior so simultaneous retries cannot race or double-count.
- Make LP course + bookshelf creation idempotent, including partially-created states; verify both rows before marking `ready`.
- Persist pending/ready/failed transitions, attempt count, last attempt time, and a safe diagnostic. Keep raw secrets/PII out of errors.
- Ensure retry failure remains failed and returns a truthful error; success is reported only after durable verification.
- Add fault-injection tests for LP unavailable, course created/shelf failed, duplicate retry, concurrent retry, process interruption, and recovery.

### 6. Legacy test-contract updates and full verification

- Replace tests that expect unenrolled protected content, title-based identity fallback, best-effort provisioning success, or client-authored scores/mastery.
- Add route-level negative and positive authorization tests, including cross-course and inactive-enrollment cases.
- Add projection, replay, migration, API contract, and provisioning fault-injection suites.
- Run targeted suites, migration upgrade/downgrade tests, then the full test suite. Report unavailable dependencies/network separately; do not mark unrun tests as passed.
- Update the adversarial status report with each finding marked FIXED / PARTIALLY FIXED / ACCEPTED RISK / REJECTED / OPEN and cite test evidence.

## Execution order

1. Inspect current branch/HEAD and revalidate every gap against the latest code; this plan is based on commit `dea07e0`.
2. Fix provisioning exception propagation and retry accounting; add fault-injection tests.
3. Define the canonical evidence/projection model and migration before changing writers.
4. Implement replay-safe atomic assessment submission.
5. Implement deterministic mastery projection and rebuild/reconciliation.
6. Separate Book and StudyPlan API contracts without breaking the compatibility alias.
7. Update legacy tests, run full verification, and revise `docs/chatgpt/reviews/adversarial-alignment-status-20261201.md`.

## Closure criteria

Do not declare closure until all six workstreams have implementation, migrations where needed, API contract documentation, positive/negative tests, and recorded test results. Any remaining limitation must be explicitly classified and justified. Keep changes focused; do not add speculative learning features or duplicate LP-owned content/sequence data.
