"""Block declarations for the reporting world.

Each module exports ``TABLES`` (list of ``TableSpec``) and ``BLOCK``
(``BlockSpec``).  ``build_default_world()`` assembles and validates the full
world in a fixed order.
"""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.blocks import (
    agent_outputs,
    book,
    content,
    course_legacy,
    pipeline,
    study_plan,
)
from learning_platform.agentic_ops.reporting.core.rp_registry import build_world
from learning_platform.agentic_ops.reporting.rp_models import ReportWorld

BLOCK_MODULES = (
    course_legacy,
    pipeline,
    book,
    study_plan,
    content,
    agent_outputs,
)

DEFAULT_WORLD = build_world(
    blocks=[module.BLOCK for module in BLOCK_MODULES],
    tables={spec.name: spec for module in BLOCK_MODULES for spec in module.TABLES},
)


def build_default_world() -> ReportWorld:
    """Return a fresh, validated copy of the default reporting world.

    A deep copy is returned so callers (tests, tooling) can mutate specs
    without corrupting the shared ``DEFAULT_WORLD`` singleton.
    """
    return DEFAULT_WORLD.model_copy(deep=True)
