# Student learning plan decisions

## DEC-001 — Use a shared-version assignment plus learner state

**Status:** Authorized and adopted for implementation.  
**Decision:** A learner assignment references an immutable LP StudyPlan version. Backend-owned progress, evidence, pacing, interventions, and completion state are attached to that assignment.  
**Rationale:** This preserves LP ownership of generated sequence/content while allowing backend-owned personalization without duplicating Book or StudyPlan data.

## Adopted product decisions

1. **Version rollover:** Existing assignments remain pinned; regenerated LP plans create new versions for new assignments. Migration is explicit and never implicit.
2. **Mastery scope:** Activity-level mastery is required initially. Objective-level mastery is not claimed until an objective-to-assessment mapping exists.
3. **Pacing authority:** Learners may set optional target dates and pacing; instructors may override them through an auditable intervention.
4. **Intervention semantics:** An unlock grants access only. It never writes mastery and never changes the assigned StudyPlan sequence.
5. **Catalogue policy:** Course listings are catalogue-visible; content consumption, activity submission, progress, notes, and flashcards require active enrollment or authorized course management.
6. **Legacy data:** Typed lesson/practice/quiz evidence is the canonical compatibility ledger during migration. Generic `student_progress` receives no new writes.
