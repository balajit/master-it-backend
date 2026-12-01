# Adversarial Review — master-it-backend Alignment

**Date:** 2026-12-01  
**Target:** `balajit/master-it-backend` (`main`, reviewed HEAD `eb094c3f26586604703e7e194d90488348ebc697`)  
**Reference:** `balajit/learning_platform` (`main`, reviewed HEAD `ebbb9a33b66ea51dc39e5fb7814df9621bbdabdf`)  
**Scope:** Backend architecture, Book/Study Plan integration, student learning/progress model, authorization, persistence and API contracts.  
**Method:** Source inspection only. Tests were not executed and no application code was changed.

## Executive assessment

**Do not treat the current backend as a fully aligned, secure student-learning backend yet.** It is a workable integration layer around `learning_platform`, but it currently combines three different concerns without a sufficiently explicit contract:

1. `learning_platform` owns document ingestion, canonical Book construction, LearningUnits and the generated StudyPlan.
2. `master-it-backend` owns courses, enrollments, its own Unit → Section → Lesson hierarchy, learner activity and progress.
3. `master-it-backend` adapts Book lessons to its own integer lesson/unit IDs for learner-facing APIs.

That separation can be valid. The risk is that the adapter is partly identity-based and partly title-based, while authorization and mastery semantics are weaker than the student-facing product implies.

The Book and Study Plan must remain distinct:
- **Book:** where the source content is, represented as Chapter → Lesson → Page → Item.
- **StudyPlan:** what the learner should study and in what order, represented by lessons, milestones and checkpoints.
- **Link:** shared LearningUnit UUID, not title or array position.

The backend's `GET /api/courses/{course_id}/study-plan` is currently a Book-shaped response, not the LP StudyPlan sequence. The actual sequence API is `GET /lp/api/documents/{doc_id}/study-plan`. This naming ambiguity is a product/API contract risk.

## Findings

### P0 — Any authenticated user can unlock another student's section

**Evidence:** `src/routers/v1.py:505` (`unlock_section_v1`).

The route requires authentication but has no instructor/admin permission check. It accepts `payload.user_id` and writes a section unlock override for that target. The docstring explicitly says there is no role guard and RBAC is future work.

**Impact:** A normal student can unlock content for themselves or another student, bypassing progression controls. This directly undermines the learning plan's sequencing and unlock rules.

**Required action:**
- Require an explicit instructor/admin permission (not merely a valid JWT).
- Authorize the actor for the course/section and the target student.
- Verify the target student is enrolled in the course.
- Audit actor, target, section, reason and timestamp.
- Add negative tests for Student/Guest, cross-course targets and non-enrolled targets.

### P0 — Learners can self-assert mastery and scores

**Evidence:** `src/routers/v1.py:209` (`submit_practice_v1`), `src/routers/v1.py:283` (`submit_quiz_v1`), and `src/schemas.py` (`PracticeSubmitRequest`, `QuizSubmitRequest`, progress update schemas).

Practice and quiz submission take a score from the client and use it directly to decide pass/mastered. The progress PATCH endpoints also accept status, best_score and completed_at from the client. No server-side answer evaluation or signed/verified assessment result is evident in these paths.

**Impact:** A learner can submit an arbitrary passing score or completion timestamp and advance progress. Progress dashboards, mastery percentages, unlock automation and any adaptive plan built on these values are therefore not trustworthy evidence of mastery.

**Required action:**
- Submit answers/attempt data; calculate scores server-side against versioned assessment content and answer keys.
- If grading must occur in a trusted external client/service, accept a verifiable signed result with assessment/version identity and anti-replay protection.
- Derive mastery server-side from verified evidence; do not accept client-authored `MASTERED` or `completed_at` as proof.
- Add tampering tests (score > max, negative score, forged completion, stale assessment version, replay).

### P1 — Content mutation routes lack role and ownership authorization

**Evidence:** `src/routers/learning.py:108` (`create_unit_endpoint`), `:157` (`update_unit_endpoint`), `:177` (`delete_unit_endpoint`); inspect the corresponding section/lesson/practice/quiz mutations in the same router.

These routes depend on `get_current_user`, but do not consistently require Instructor/Admin permission or prove that the actor owns or manages the course. For example, creating a unit checks only that the course exists; updating/deleting a unit fetches by ID and mutates it.

**Impact:** Any authenticated account may be able to alter shared course structure, including content and progression dependencies.

**Required action:** Centralize authorization dependencies for course roles and ownership. Apply them to every write route and test Student, Guest, unrelated instructor and authorized instructor separately.

### P1 — Enrollment is not consistently enforced on learner content routes

**Evidence:** `src/routers/v1.py:137` onward (unit/lesson/practice/quiz reads), `:441` (`list_units_v1`), and `src/routers/courses.py:211` (`get_course_study_plan`).

Enrollment is persisted (`CourseEnrollmentModel`, `src/database/models.py:224`) and a resume endpoint is user-scoped, but several content reads fetch the course/unit/lesson by ID without an evident active-enrollment check. Course listing/getting also returns all courses through unfiltered repository methods (`src/database/repositories/courses.py:64,90`). This may be intentional for a public catalogue, but the policy is not explicit at the route boundary.

**Impact:** The backend cannot reliably distinguish catalogue visibility from permission to consume enrolled course content. A valid account may access content by guessing IDs.

**Required action:** Define separate catalogue, preview, enrolled-learner and instructor policies. Enforce enrollment/ownership at service/repository boundaries for protected content and test cross-course ID access.

### P1 — Book-to-backend lesson mapping silently falls back to title matching

**Evidence:** `src/routers/courses.py:473` (`_fetch_book_chapters`); `src/database/repositories/learning.py:1058` and `:1090`.

The adapter first maps `BookLesson.unit_id` to backend `LessonModel.plan_lesson_id`, which is the correct direction. If that fails, it falls back to case-insensitive title matching and selects the first available candidate ordered by display order/ID. Duplicate titles, renamed lessons, incomplete mappings or stale backend rows can therefore produce a plausible but incorrect mapping. No surfaced confidence/diagnostic accompanies the fallback.

**Impact:** Book content can be attached to the wrong backend lesson, so progress, notes, flashcards and unlock state may refer to a different learning activity than the content being displayed. This violates the LP design's rule that LearningUnit IDs are the linking contract and titles/order must not be used as the join key.

**Required action:**
- Treat UUID/identity mapping as mandatory for validated associations.
- If legacy title fallback is temporarily required, make it explicit low-confidence compatibility behavior, reject ambiguous candidates, and emit structured diagnostics.
- Add a consistency validator for Book Lesson LearningUnit UUID ↔ backend lesson `plan_lesson_id`, including missing, duplicate, stale and ambiguous mappings.
- Never silently select the first title match.

### P1 — Course creation can commit a split-brain course

**Evidence:** `src/routers/courses.py:55-93` and `:121-174`.

The backend course is committed first. Creation of the corresponding LP course and bookshelf is best-effort and catches/logs failures without rolling back or creating a durable retry record. A course can therefore exist in the backend but not in LP, while bookshelf/book APIs require the LP-side course.

**Impact:** The user receives a successful course-create response even though the course is only partially provisioned. Subsequent LP-backed features can fail or show empty results indefinitely.

**Required action:** Use a durable provisioning state/outbox and retry worker, or a coordinated transaction where the database architecture permits it. Return an explicit pending/failed provisioning state; do not report full success for a missing LP mirror. Add fault-injection tests at each write boundary.

### P1 — Duplicate student progress models obscure the source of truth

**Evidence:** `src/database/models.py:126` (`StudentProgressModel`), `:246` (`UserLessonProgressModel`), plus `UserPracticeProgressModel` and `UserQuizProgressModel`.

The schema contains a generic `student_progress(student_id, node_id, status, continuous_score)` model and a separate typed set of per-user lesson/practice/quiz progress tables. The reviewed API paths use the typed tables; the generic model appears to be a parallel/legacy concept. The repository also has both `FlashcardModel` and `UserFlashcardModel` families.

**Impact:** Future features may write to one model and read another, or report inconsistent mastery. The relationship between generic node-level progress and typed activity progress is not made explicit in the reviewed model/API surface.

**Required action:** Declare one canonical progress ledger and document any projections/legacy tables. Add migration/read-path tests before retiring or repurposing anything. Do not add another per-student plan/progress table until this ownership is settled.

### P2 — Progress semantics are not yet a complete learning-plan contract

**Evidence:** `src/services/progress.py`; `src/database/models.py:224-256`.

The backend records completion/attempts/scores and calculates statuses, but the reviewed schema does not expose a cohesive per-student learning-plan aggregate with learner-specific goals, target dates, pacing, assigned plan version, adaptation decisions or review cadence. LP's Book/StudyPlan requirements explicitly put a new learner progress/enrollment/personalization model out of scope; the backend is where these learner-specific concerns should be owned if required by product.

**Impact:** The generated StudyPlan is a document-level sequence, not by itself an individualized student plan. Enrollment plus activity progress is a useful foundation, but it does not prove that a learner has an assigned, version-pinned and personalized plan.

**Required action:** Product-owner decision: is the student learning plan simply an enrolled learner's progress through the shared document StudyPlan, or a separate individualized plan? If individualized, define its lifecycle and relationship to StudyPlan before expanding the schema.

### P2 — Mastery status rules need a versioned domain contract

**Evidence:** `src/services/progress.py` (`determine_lesson_status`, `determine_practice_status`, `determine_quiz_status`).

Lesson mastery is inferred from a completion timestamp; practice mastery compares `best_score` with `required_correct`; quiz mastery uses a fixed 70% threshold. These may be acceptable current defaults, but they are not a unified, versioned mastery policy and are not visibly tied to learning objectives, assessment versions or prerequisite evidence.

**Impact:** The displayed status can diverge from the StudyPlan's intended objectives and difficulty-based checkpoints. A global fixed threshold may not reflect course-specific assessment policy.

**Required action:** Define mastery per activity type and assessment version, including score scale, pass threshold, attempt policy, completion evidence and prerequisite unlock policy. Make status derivation deterministic and test boundary cases.

### P2 — API naming conflates Book and StudyPlan

**Evidence:** `src/routers/courses.py:211`; LP read route `src/learning_platform/api/routes/documents_read.py:205-270`.

The backend course endpoint returns CanonicalBook-derived chapters/lessons/pages/items. LP's document endpoint returns the StudyPlan lessons, milestones, checkpoints, objectives and prerequisites. Both are described as a "study plan" at different levels.

**Impact:** Client developers may consume the Book hierarchy as the learner sequence and miss prerequisite ordering, objectives, milestones or checkpoint semantics.

**Required action:** Preserve compatibility but clarify naming/documentation: call the course endpoint a Book/content outline (or explicitly label the response `book`), and expose/aggregate the LP StudyPlan sequence separately. Document which endpoint is canonical for content navigation vs learning order.

## Alignment matrix

| Concern | learning_platform source of truth | Backend current state | Assessment |
|---|---|---|---|
| Document ingestion and canonical document | LP pipeline/service | LP sub-app mounted at `/lp` | Aligned ownership |
| Book hierarchy | CanonicalBook → Chapter → Lesson → Page → Item | Course adapter serializes Book hierarchy | Directionally aligned |
| Learning sequence | StudyPlan → Lessons/Milestones/Checkpoints | Course route named study-plan returns Book shape | Contract ambiguity |
| Shared identity | LearningUnit UUID | `LessonModel.plan_lesson_id` string plus integer IDs | Partial; title fallback unsafe |
| StudyPlan persistence | Unique plan per document; replace transactionally | LP repository `replace_for_document`; unique constraint model + migrations lp008/lp009 | LP implementation appears aligned |
| Objectives/prerequisites | LP StudyPlan lesson metadata and read API | Exposed by LP document read API; not by Book-shaped course response | LP aligned; adapter does not surface sequence |
| Student enrollment | Backend concern | CourseEnrollmentModel and enrollment endpoint | Foundation exists; enforcement inconsistent |
| Student progress | Backend concern | Typed per-user progress + generic legacy model | Partial; source-of-truth ambiguity |
| Mastery verification | Backend concern | Client-supplied scores/statuses accepted | Not trustworthy as authoritative mastery |
| Instructor controls | Backend concern | Unlock endpoint lacks role guard | Not aligned / unsafe |
| Personalized plan | Separate product decision | No cohesive per-student plan aggregate identified | Open decision |

## Required remediation order

1. **Close authorization holes:** unlock RBAC, content mutation role/ownership, learner enrollment checks.
2. **Make assessment evidence trustworthy:** server-side scoring or signed verified results; derive mastery on server.
3. **Make identity mapping strict:** LearningUnit UUID mapping, diagnostics and no silent ambiguous title selection.
4. **Define course provisioning consistency:** durable retry/state for LP mirror creation.
5. **Clarify learner plan ownership:** shared StudyPlan plus per-user progress vs individualized plan entity.
6. **Rationalize progress models and mastery rules:** one canonical ledger and versioned policy.
7. **Clarify API semantics:** separate Book content navigation from StudyPlan learning sequence.

## Test gaps to add

- Student/Guest cannot unlock sections or mutate course structure.
- Instructor can only unlock sections for students in an authorized course.
- Non-enrolled learner cannot fetch protected content or submit activity.
- Client cannot mark lesson mastered by sending a timestamp/status alone.
- Client cannot submit impossible or forged practice/quiz scores.
- Duplicate/ambiguous title mapping produces a diagnostic and no arbitrary association.
- Every eligible LP LearningUnit has exactly one backend lesson mapping where the adapter requires one.
- LP course/shelf creation failure leaves a durable retryable provisioning state.
- Progress views use the canonical ledger and are consistent after reprocessing/re-enrollment.
- Book API and StudyPlan API return distinct, documented response contracts.

## Open decisions

1. Is the course catalogue public to every authenticated user, or filtered by ownership/visibility?
2. Is the student learning plan simply progress through a shared StudyPlan, or a personalized, version-pinned plan?
3. Which activity types count as mastery, and what evidence is authoritative?
4. Are legacy title-based lesson mappings still required for existing courses, and what is the retirement plan?
5. Which progress tables are canonical, and which are legacy/projections?

## Source references

- Backend entry point: `src/main.py` (LP mounted at `/lp`).
- Backend Book adapter and course endpoints: `src/routers/courses.py`.
- Backend learning CRUD: `src/routers/learning.py`.
- Backend learner API: `src/routers/v1.py`.
- Backend models and repositories: `src/database/models.py`, `src/database/repositories/courses.py`, `src/database/repositories/learning.py`.
- LP StudyPlan repository/model/read API: `src/learning_platform/infrastructure/persistence/repositories/sequence.py`, `src/learning_platform/infrastructure/persistence/models/sequence.py`, `src/learning_platform/api/routes/documents_read.py`.
- LP governing design/decisions: `docs/chatgpt/designs/book_studyplan_requirements_design.md`, `docs/chatgpt/decisions/book_studyplan_owner_decisions.md`.

**Qualification:** This is an adversarial source review, not a penetration test or runtime certification. Confirmed code-path risks are separated from product-policy questions. No tests were run.
