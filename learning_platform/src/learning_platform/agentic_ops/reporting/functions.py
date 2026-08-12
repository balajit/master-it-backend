"""Outward-facing function bundles that group internal blocks.

MCP tools are named after these bundles (e.g. ``db.report_study_plan_entries``);
the blocks themselves are internal machinery.
"""

from __future__ import annotations

STUDY_PLAN_BLOCKS: tuple[str, ...] = (
    "pipeline",
    "book",
    "study_plan",
    "content",
    "agent_outputs",
)

COURSE_BLOCKS: tuple[str, ...] = ("course_legacy",)

ALL_BLOCKS: tuple[str, ...] = (
    "course_legacy",
    "pipeline",
    "book",
    "study_plan",
    "content",
    "agent_outputs",
)

BUNDLES: dict[str, tuple[str, ...]] = {
    "study_plan": STUDY_PLAN_BLOCKS,
    "course": COURSE_BLOCKS,
    "document": ALL_BLOCKS,
    "all": ALL_BLOCKS,
}
