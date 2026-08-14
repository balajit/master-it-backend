from dataclasses import dataclass
from typing import Dict, Any
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

# Using your PartitioningStrategy enum
class PartitioningStrategy(str, Enum):
    BY_GROUP = "by_group"
    BY_UNIT = "by_unit"
    FLAT_SINGLE_BOOK = "flat_single"
    HYBRID_SMART = "hybrid_smart"

class PartitionConfig(BaseModel):
    strategy: PartitioningStrategy = PartitioningStrategy.HYBRID_SMART
    max_nodes_per_book: int = 500     # Threshold for slicing oversized books
    min_pages_for_multi_book: int = 3 # If total pages < N, collapse to FLAT_SINGLE_BOOK

@dataclass
class StrategySelectionResult:
    selected_strategy: PartitioningStrategy
    reasoning: str
    total_pages: int
    unit_count: int
    group_count: int
    avg_pages_per_group: float


class AutoStrategySelector:
    """
    Analyzes the universal navigation tree topology and automatically determines
    the optimal Book partitioning strategy.
    """
    def __init__(
            self,
            flat_threshold: int = 5,       # Under 5 total pages -> Single Book
            max_books_cap: int = 25,        # If BY_GROUP yields >25 books -> Fallback to BY_UNIT
            min_pages_per_group: float = 2.0 # If groups average <2 pages -> Fallback to BY_UNIT
    ):
        self.flat_threshold = flat_threshold
        self.max_books_cap = max_books_cap
        self.min_pages_per_group = min_pages_per_group

    def select_strategy(self, tree: Dict[str, Any]) -> StrategySelectionResult:
        units = tree.get("units", [])
        unit_count = len(units)

        # Calculate tree topology metrics
        groups_flat = [g for u in units for g in u.get("groups", [])]
        group_count = len(groups_flat)

        total_pages = sum(
            len(group.get("pages", []))
            for group in groups_flat
        )

        avg_pages_per_group = total_pages / group_count if group_count > 0 else 0.0

        # -----------------------------------------------------------------
        # HEURISTIC DECISION MATRIX
        # -----------------------------------------------------------------

        # Rule 1: Very Small Sites or Single-Page Docs
        if total_pages <= self.flat_threshold:
            return StrategySelectionResult(
                selected_strategy=PartitioningStrategy.FLAT_SINGLE_BOOK,
                reasoning=f"Total pages ({total_pages}) <= threshold ({self.flat_threshold}). Combining into 1 single book.",
                total_pages=total_pages,
                unit_count=unit_count,
                group_count=group_count,
                avg_pages_per_group=avg_pages_per_group
            )

        # Rule 2: Fragmentation Check (Too many sparse groups)
        if group_count > self.max_books_cap and avg_pages_per_group < self.min_pages_per_group:
            return StrategySelectionResult(
                selected_strategy=PartitioningStrategy.BY_UNIT,
                reasoning=f"BY_GROUP would create {group_count} books with thin content (avg {avg_pages_per_group:.1f} pages/group). Merging into BY_UNIT.",
                total_pages=total_pages,
                unit_count=unit_count,
                group_count=group_count,
                avg_pages_per_group=avg_pages_per_group
            )

        # Rule 3: Broad Multi-Tab Documentation (e.g. Stripe/AWS style)
        if unit_count > 1 and group_count / unit_count > 8:
            return StrategySelectionResult(
                selected_strategy=PartitioningStrategy.BY_GROUP,
                reasoning=f"Strong structural hierarchy detected ({unit_count} units, {group_count} groups). Partitioning 1:1 by group.",
                total_pages=total_pages,
                unit_count=unit_count,
                group_count=group_count,
                avg_pages_per_group=avg_pages_per_group
            )

        # Rule 4: Shallow Trees or Default Strategy
        if group_count > 0 and avg_pages_per_group >= self.min_pages_per_group:
            return StrategySelectionResult(
                selected_strategy=PartitioningStrategy.BY_GROUP,
                reasoning=f"Well-balanced group distribution ({group_count} groups, avg {avg_pages_per_group:.1f} pages/group). Using BY_GROUP.",
                total_pages=total_pages,
                unit_count=unit_count,
                group_count=group_count,
                avg_pages_per_group=avg_pages_per_group
            )

        # Fallback Default
        return StrategySelectionResult(
            selected_strategy=PartitioningStrategy.BY_UNIT,
            reasoning="Fallback strategy applied: Grouping by top navigation units.",
            total_pages=total_pages,
            unit_count=unit_count,
            group_count=group_count,
            avg_pages_per_group=avg_pages_per_group
        )