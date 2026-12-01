# Student learning plan design

## Ownership boundary

```text
Book (learning_platform)
  -> StudyPlan version (learning_platform)
  -> Student plan assignment (master-it-backend)
  -> Learning activity/evidence (master-it-backend)
  -> Derived progress and mastery (master-it-backend)
```

`learning_platform` remains authoritative for generated content, LearningUnit identity, StudyPlan sequencing, objectives, prerequisites, milestones, checkpoints, and StudyPlan versions. `master-it-backend` owns the learner-specific assignment and mutable state. The backend must reference LP entities by UUID and must not copy their hierarchy or sequence into a competing source of truth.

## Decision: combination model

The recommended model combines option 1 and option 2:

1. A student progresses through a shared StudyPlan version.
2. The backend creates a student-specific assignment that references that immutable StudyPlan version and stores learner state around it.

The assignment is not a copied StudyPlan. It is a stateful projection containing the learner, course, LP document/StudyPlan UUID, assigned version, lifecycle state, pacing metadata, optional target date, and intervention history.

## Lifecycle

1. **Available:** course and LP StudyPlan are visible according to catalogue policy.
2. **Assigned:** enrollment pins a StudyPlan version and creates the learner assignment.
3. **Active:** learner activity produces server-verified evidence.
4. **Blocked or adapted:** prerequisite state or instructor intervention changes eligibility without changing LP content.
5. **Completed:** all required objectives/checkpoints satisfy the mastery policy for the assigned version.
6. **Archived:** assignment remains auditable after withdrawal, replacement, or plan-version migration.

## State and semantics

- Goals and objectives are read from the assigned LP StudyPlan version; learner-specific goal progress is backend state.
- Sequence and prerequisites are read from LP; backend derives eligibility from verified evidence and recorded interventions.
- Pacing, target dates, and adaptation decisions are backend state and must have explicit actor/ownership rules.
- Assessment attempts must identify the LearningUnit, assessment UUID, content version, answer/evaluation evidence, score, and verification outcome.
- Mastery is derived state, never a client-authored status or timestamp.
- Completion and achievement are derived from the assigned version and its mastery policy.

## Avoided duplication

The backend must not persist Book pages/items, StudyPlan lesson text, or LP sequence positions as authoritative copies. It may cache response data with an explicit invalidation/version policy, but UUID identity and LP version remain authoritative.

## Product decisions required before schema expansion

- How StudyPlan regeneration affects active assignments.
- Whether learners may change target dates or pacing without instructor approval.
- Which objectives and evidence types are required for mastery.
- Whether manual unlocks expire and whether they bypass prerequisites or only grant access.
- Whether course catalogue visibility is public, authenticated, enrolled-only, or instructor-scoped.
