"""Default deterministic rule set for triage (lp_* graph only)."""

from __future__ import annotations

from learning_platform.agentic_ops.rules.models import (
    CrossTableMinimumRule,
    RuleSet,
    TableNonEmptyRule,
)


def build_default_rule_set() -> RuleSet:
    """Return default rules for lp_* study-plan integrity.

    The schema graph is derived automatically from the DB foreign keys, so no
    explicit FK-integrity rules are needed here.
    """
    return RuleSet(
        name="default-db-triage",
        version="2.0.0",
        rules=[
            TableNonEmptyRule(
                id="table.lp_documents.non_empty",
                description="lp_documents table must contain at least one row",
                severity="warning",
                table_name="lp_documents",
            ),
            CrossTableMinimumRule(
                id="ratio.lp_book_page.to.lp_book_lesson",
                description="book pages should exist for each book lesson",
                severity="warning",
                driving_table="lp_book_lesson",
                dependent_table="lp_book_page",
                minimum_ratio=1.0,
            ),
        ],
    )
