# Student learning plan contract

The backend uses a combination model: `learning_platform` owns the immutable, generated StudyPlan and its versioned learning sequence; `master-it-backend` owns a student's assignment to that plan plus mutable learner state. The first implementation remains compatible with the existing enrollment and typed activity-progress tables: enrollment is the assignment, and the typed progress ledger is the learner state.

The assignment must be pinned to a StudyPlan version before the backend can claim an individualized plan. Until that persistence contract is available, the backend must not infer identity from lesson titles, display order, or array positions and must not copy Book or StudyPlan content into its own schema.

## Student-owned state

- assignment: learner, course, StudyPlan identity/version, lifecycle status, pacing and optional target date;
- evidence: server-verified activity attempts and their assessment/content version;
- derived state: progress, mastery, prerequisite eligibility, completion and achievement;
- intervention: instructor unlocks and adaptations, with actor, target, reason and timestamp.

## Product decisions still required

1. Which StudyPlan version is assigned when LP regenerates a plan, and whether existing learners are grandfathered.
2. Which objectives and assessment types constitute mastery for each activity.
3. Whether pacing and target dates are learner-editable or instructor-controlled.
4. Whether an instructor unlock is temporary, permanent, or expires.

Until those decisions are made, mastery must be derived only from verified evidence and the backend must not expose client-authored scores or mastery as authoritative state.
