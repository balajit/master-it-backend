# Adversarial alignment status

**Date:** 2026-12-01  
**Scope:** Independent validation of `adversarial-alignment-review-20261201.md` against the current working tree.

## Executive conclusion

The review is substantially confirmed. The repository has a useful foundation—course enrollment, typed activity progress, LP mounting, and UUID-bearing `plan_lesson_id`—but it is not yet a trustworthy complete student-learning backend. The prior working-tree patch improves authorization and removes title fallback, but it does not by itself resolve trusted assessment, canonical progress, durable provisioning, or the complete learner-plan contract.

## Finding status

| Finding | Status | Independent validation |
|---|---|---|
| Unrestricted section unlock | PARTIALLY FIXED | The current patch adds instructor/admin, course-owner, and target-enrollment checks. Audit reason/timestamp policy and complete negative route tests are still missing. |
| Client-authored scores/mastery | PARTIALLY FIXED | Server-side answer evaluation and immutable verified attempts now exist when an answer key is configured. Replay protection, policy-driven mastery projection, and complete route tests remain. |
| Content mutation authorization | PARTIALLY FIXED | Course, unit, section, lesson, practice, and quiz writes have manager checks. Complete cross-course ownership tests remain. |
| Learner enrollment enforcement | PARTIALLY FIXED | Unit, Book, lesson, practice, quiz, unit-list, resume, and legacy progress paths have access checks. Notes and flashcard endpoints still lack proven course-enrollment checks. |
| Title-based identity fallback | FIXED for the edited adapter path | The edited Book adapter no longer selects the first title match. A UUID consistency validator and complete mapping tests are still required. |
| Split-brain course creation | PARTIALLY FIXED | Durable provisioning state and explicit retry endpoint now exist. Retry-attempt accounting and fault-injection recovery remain. |
| Duplicate progress sources | PARTIALLY FIXED | Typed activity evidence is documented as canonical for compatibility and new assessment attempts are separate immutable evidence. Generic-ledger retirement/projection migration remains. |
| Incomplete student learning-plan contract | PARTIALLY FIXED | Authorized pinned-assignment model and additive schema now exist; lifecycle endpoints and LP version discovery remain. |
| Unversioned mastery rules | PARTIALLY FIXED | Assessment versions and versioned mastery-policy storage now exist. Policy-driven mastery projection and objective mapping remain. |
| Book/StudyPlan API ambiguity | OPEN | The backend endpoint remains named `study-plan` while returning Book-shaped content; the LP sequence is not separately exposed through a backend contract. |

## Additional risks identified

- Returning `422` for score submission is a safe interim stop, but it is not a learning capability and may break existing clients.
- Authorization helpers depend on role/permission claims supplied by the session layer; role assignment and permission freshness were not independently certified in this review.
- The course manager policy is owner-based and does not yet model instructor membership separate from course ownership.
- Existing integer lesson/unit IDs remain internal learner API identities; the cross-service identity is only safe where `plan_lesson_id` is present and unique.
 - Mastery projection is not yet fully driven from assessment attempts and policy records.

## Verification performed

- `python -m compileall` on modified implementation and test files: **passed**.
- `git diff --check`: **passed**.
- `pytest -q src/tests/test_authorization_policies.py`: **3 passed**.
- `pytest -q src/tests/test_authorization_policies.py src/tests/test_courses.py`: **3 passed, 11 failed**.

- `pytest -q src/tests/test_courses.py src/tests/test_authorization_policies.py src/tests/test_migrations_additive.py`: **42 passed**.
- `pytest -q src/tests/test_progress_service.py src/tests/test_notes_endpoints.py src/tests/test_flashcard_endpoints.py src/tests/test_learning_auth.py src/tests/test_learning_service_flags.py`: **110 passed**.
- Combined targeted verification including assessment tests: **156 passed**.

The course failures are expected regression signals from the incomplete remediation: existing tests assume un-enrolled access to the protected Book endpoint, patch the removed title-fallback symbol, and expect best-effort LP provisioning behavior. They must be rewritten alongside the final contracts; they are not evidence that the remediation is complete. `uv run` checks could not start because dependency resolution attempted an unavailable external download and DNS/network access failed.
