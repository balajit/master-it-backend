# Adversarial remediation plan

## Stage 1 — Validation (complete)

- Confirm each review finding against routes, models, repositories, adapters, and tests.
- Record partial fixes separately from complete resolution.
- Establish the Book → StudyPlan → Student Plan → Activity → Evidence → Mastery boundary.

Evidence: source validation is recorded in `docs/chatgpt/reviews/adversarial-alignment-status-20261201.md`.

## Stage 2 — Decisions and contracts (complete for this authorized scope)

- Approve the combination student-plan model and unresolved product decisions.
- Define catalogue, preview, enrolled learner, instructor, and administrator policies.
- Define the canonical progress ledger and migration/projection strategy.
- Define assessment attempt, verification, replay, and mastery-policy contracts.
- Define separate Book content and StudyPlan sequence API contracts.

The authorized decisions are recorded in `docs/chatgpt/decisions/student-learning-plan-decisions.md`.

## Stage 3 — P0 (partially complete)

- Complete authorization tests for every instructor operation and cross-course target.
- Replace score-only submission with trusted server evaluation or signed verified results.
- Remove client-authored mastery/completion writes.
- Derive mastery only from verified evidence.

Authorization controls, server-side answer evaluation, immutable attempts, and direct client-authored mastery blocking are implemented. Replay protection and full verified-evidence mastery projection remain incomplete.

## Stage 4 — P1 (partially complete)

- Apply enrollment/ownership policy at service boundaries for all protected endpoints.
- Add strict UUID mapping validation and diagnostics.
- Add durable course provisioning state/outbox and retry behavior.
- Select and document one canonical progress source.

UUID-only mapping, additive provisioning state, explicit provisioning retry, and typed progress as the compatibility canonical ledger are implemented. Complete protected-endpoint coverage, mapping diagnostics, and generic-ledger retirement remain incomplete.

## Stage 5 — P2 (partially complete)

- Implement version-pinned student assignments only after product decisions are approved.
- Add versioned mastery rules tied to objectives and assessment versions.
- Expose Book navigation and StudyPlan sequence as distinct contracts.
- Implement lifecycle, intervention, pacing, completion, and achievement semantics.

## Stage 6 — Verification (partially complete)

- Run unit, API, migration, integration, and fault-injection tests.
- Verify additive migrations and rollback/read compatibility.
- Reassess every original finding and update the status review.

Verified evidence currently includes:

- `pytest -q src/tests/test_courses.py src/tests/test_authorization_policies.py src/tests/test_migrations_additive.py`: 42 passed.
- `pytest -q src/tests/test_progress_service.py src/tests/test_notes_endpoints.py src/tests/test_flashcard_endpoints.py src/tests/test_learning_auth.py src/tests/test_learning_service_flags.py`: 110 passed.
- `python -m compileall -q src alembic/versions/ab12cd34ef56_add_course_provisioning_state.py`: passed.
- `git diff --check`: passed.

Full suite closure remains blocked by legacy tests that still assert unsafe client-authored progress and by unavailable `uv` dependency resolution for the Alembic subprocess test.
