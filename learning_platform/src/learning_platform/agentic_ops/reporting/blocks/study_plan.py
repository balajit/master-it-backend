"""Study-plan reporting block: plans, milestones, lessons, checkpoints, and
learning units.
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.blocks.defaults import LP_DOC_SCOPE_ANCHOR
from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ScopeAnchor,
    TableSpec,
    fk_link,
)

TABLES: list[TableSpec] = [
    TableSpec(
        name="lp_study_plans",
        links=[
            fk_link(
                "lp_study_plans.document_id->lp_documents.id",
                "lp_study_plans",
                "lp_documents",
                "document_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_milestones",
        links=[
            fk_link(
                "lp_milestones.study_plan_id->lp_study_plans.id",
                "lp_milestones",
                "lp_study_plans",
                "study_plan_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_lessons",
        links=[
            fk_link(
                "lp_lessons.study_plan_id->lp_study_plans.id",
                "lp_lessons",
                "lp_study_plans",
                "study_plan_id",
            ),
            fk_link(
                "lp_lessons.unit_id->lp_learning_units.id",
                "lp_lessons",
                "lp_learning_units",
                "unit_id",
            ),
            fk_link(
                "lp_lessons.milestone_id->lp_milestones.id",
                "lp_lessons",
                "lp_milestones",
                "milestone_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_checkpoints",
        links=[
            fk_link(
                "lp_checkpoints.milestone_id->lp_milestones.id",
                "lp_checkpoints",
                "lp_milestones",
                "milestone_id",
            ),
            fk_link(
                "lp_checkpoints.study_plan_id->lp_study_plans.id",
                "lp_checkpoints",
                "lp_study_plans",
                "study_plan_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_learning_units",
        links=[
            fk_link(
                "lp_learning_units.document_id->lp_documents.id",
                "lp_learning_units",
                "lp_documents",
                "document_id",
            ),
        ],
    ),
]

ANCHORS = {
    "global": ScopeAnchor(table=None, predicate="1=1"),
    "course": ScopeAnchor(table=None, predicate="1=0"),
    "document": LP_DOC_SCOPE_ANCHOR,
}

BLOCK = BlockSpec(
    name="study_plan",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
