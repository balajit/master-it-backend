from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

from learning_platform.stages.html_parser.partitioning_strategy import PartitionConfig, PartitioningStrategy


@dataclass
class BookPartitionSpec:
    """Defines the boundaries and metadata for a single CanonicalDocument/Book to be scraped."""
    title: str
    unit_title: str
    group_title: str
    pages: List[Dict[str, str]]  # List of {"title": ..., "url": ...}


class DocumentTreePartitioner:
    """
    Generalized partitioner that translates a discovered navigation hierarchy
    into individual Book Partition Specifications based on selected strategies.
    """
    def __init__(self, config: Optional[PartitionConfig] = None):
        self.config = config or PartitionConfig()

    def partition_tree(self, tree: Dict[str, Any], site_title: str) -> List[BookPartitionSpec]:
        units = tree.get("units", [])

        # Calculate total page count across all units and groups
        total_pages = sum(
            len(group.get("pages", []))
            for unit in units
            for group in unit.get("groups", [])
        )

        # -----------------------------------------------------------------
        # STRATEGY RESOLUTION: Handle Fallbacks & Defaults
        # -----------------------------------------------------------------
        resolved_strategy = self.config.strategy

        if resolved_strategy == PartitioningStrategy.HYBRID_SMART:
            if total_pages < self.config.min_pages_for_multi_book:
                resolved_strategy = PartitioningStrategy.FLAT_SINGLE_BOOK
            elif len(units) > 1 and total_pages > 40:
                resolved_strategy = PartitioningStrategy.BY_UNIT
            else:
                resolved_strategy = PartitioningStrategy.BY_GROUP

        # -----------------------------------------------------------------
        # EXECUTE STRATEGY
        # -----------------------------------------------------------------
        if resolved_strategy == PartitioningStrategy.FLAT_SINGLE_BOOK:
            return self._partition_flat(units, site_title)

        elif resolved_strategy == PartitioningStrategy.BY_UNIT:
            return self._partition_by_unit(units, site_title)

        else:  # BY_GROUP (Default)
            return self._partition_by_group(units, site_title)

    def _partition_flat(self, units: List[Dict[str, Any]], site_title: str) -> List[BookPartitionSpec]:
        """Combines all units and groups into a single unified Book spec."""
        all_pages = []
        for unit in units:
            for group in unit.get("groups", []):
                all_pages.extend(group.get("pages", []))

        return [
            BookPartitionSpec(
                title=f"{site_title} - Complete Guide",
                unit_title="Main",
                group_title="All Topics",
                pages=all_pages,
            )
        ]

    def _partition_by_unit(self, units: List[Dict[str, Any]], site_title: str) -> List[BookPartitionSpec]:
        """Groups all sidebar pages under a Top Tab/Unit into a single Book spec."""
        specs = []
        for unit in units:
            unit_title = unit.get("unit_title", "Unit")
            unit_pages = []
            for group in unit.get("groups", []):
                unit_pages.extend(group.get("pages", []))

            if unit_pages:
                specs.append(
                    BookPartitionSpec(
                        title=f"{site_title} - {unit_title}",
                        unit_title=unit_title,
                        group_title="All Groups",
                        pages=unit_pages,
                    )
                )
        return specs

    def _partition_by_group(self, units: List[Dict[str, Any]], site_title: str) -> List[BookPartitionSpec]:
        """Creates a distinct Book spec for every Sidebar Group (1:1 mapping)."""
        specs = []
        for unit in units:
            unit_title = unit.get("unit_title", "Unit")
            for group in unit.get("groups", []):
                group_title = group.get("group_title", "Group")
                group_pages = group.get("pages", [])

                if group_pages:
                    specs.append(
                        BookPartitionSpec(
                            title=f"{unit_title} - {group_title}",
                            unit_title=unit_title,
                            group_title=group_title,
                            pages=group_pages,
                        )
                    )
        return specs