from typing import Any, Dict, List, Literal, Optional, Set, Union
from pydantic import BaseModel, Field

# ==========================================
# OBJECT VALIDATION SCHEMAS
# ==========================================


class TraversalConfig(BaseModel):
    """Configuration rules controlling how the tree crawler traverses the graph."""

    allow_list: Optional[Set[str]] = Field(default=None)
    block_list: Optional[Set[str]] = Field(default=None)
    max_depth: Optional[int] = Field(default=None)
    default_initial_column: str = Field(default="id")


class DataRow(BaseModel):
    """Represents a single database record row with dynamic column key/value storage."""

    row_data: Dict[str, Any] = Field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.row_data.get(key, default)


class TableData(BaseModel):
    """Container model tracking both populated, empty, and WIP tabular execution footprints."""

    name: str = Field(description="The matching name signature of the database table.")
    trace_status: Literal["populated", "empty_data", "skipped_by_config"] = Field(
        description="The terminal resolution state of this specific graph node during processing."
    )
    queried_with_column: str = Field(
        description="The evaluation column index targeted for matching filter criteria hooks."
    )
    queried_with_values: List[Any] = Field(
        description="The lookahead parameter identifiers dispatched to the database engine."
    )
    row_count: int = Field(
        default=0, description="Total number of matching active records pulled."
    )
    labels: List[str] = Field(
        default_factory=list,
        description="Array listing discovered columns from description headers.",
    )
    data: List[DataRow] = Field(
        default_factory=list, description="Collection containing individual row payloads."
    )


class TraversalSuccessResponse(BaseModel):
    """The master outcome envelope enclosing multi-tier graph data extractions and WIP trails."""

    status: Literal["completed"] = "completed"
    start_node: str
    initial_ids: List[Any]
    upstream_data: Dict[str, TableData] = Field(default_factory=dict)
    downstream_data: Dict[str, TableData] = Field(default_factory=dict)

