import json
from typing import Any, Dict, List, Literal, Optional, Set, Union

from pydantic import BaseModel, Field, field_validator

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

    @field_validator("row_data", mode="before")
    @classmethod
    def parse_jsonb_strings(cls, value: Any) -> Dict[str, Any]:
        if not isinstance(value, dict):
            return value
        cleaned_data: dict[str, Any] = {}
        for column_name, column_value in value.items():
            if isinstance(column_value, str):
                stripped = column_value.strip()
                if (stripped.startswith("{") and stripped.endswith("}")) or (
                    stripped.startswith("[") and stripped.endswith("]")
                ):
                    try:
                        cleaned_data[column_name] = json.loads(stripped)
                        continue
                    except json.JSONDecodeError:
                        pass
            cleaned_data[column_name] = column_value
        return cleaned_data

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

