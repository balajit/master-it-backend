import asyncio
import json
from typing import Any, Dict, List, Literal, Optional, Set
import networkx as nx
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from sql_metadata_gen import SQLMetadataManager


class TraversalConfig(BaseModel):
    allow_list: Optional[Set[str]] = Field(default=None)
    block_list: Optional[Set[str]] = Field(default=None)
    max_depth: Optional[int] = Field(default=None)
    default_initial_column: str = Field(default="id")


class DataRow(BaseModel):
    row_data: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("row_data", mode="before")
    @classmethod
    def parse_jsonb_strings(cls, value: Any) -> Dict[str, Any]:
        if not isinstance(value, dict):
            return value

        cleaned_data = {}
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
    name: str
    trace_status: Literal["populated", "empty_data", "skipped_by_config"]
    queried_with_column: str
    queried_with_values: List[Any]
    row_count: int = 0
    labels: List[str] = Field(default_factory=list)
    data: List[DataRow] = Field(default_factory=list)


class TraversalSuccessResponse(BaseModel):
    status: Literal["completed"] = "completed"
    start_node: str
    initial_ids: List[Any]
    upstream_data: Dict[str, TableData] = Field(default_factory=dict)
    downstream_data: Dict[str, TableData] = Field(default_factory=dict)


class FullTreeTriageReportingService:

    def __init__(self):
        # 👈 No session saved to self! Reusable server instance.
        self.metadata_manager = SQLMetadataManager()
        self.graph: Optional[nx.DiGraph] = None

    async def boot_up(self, session: AsyncSession):
        """Builds graph layout once per server lifetime."""
        self.graph = await self.metadata_manager.get_schema_graph(session)

    async def fetch_full_tree_context(
        self,
        session: AsyncSession,  # 👈 Dynamic session injected per call
        start_table: str,
        start_ids: List[Any],
        config: Optional[TraversalConfig] = None,
    ) -> Dict[str, Any]:
        if self.graph is None:
            raise RuntimeError(
                "Service graph has not been loaded. Run await boot_up(session) first."
            )

        run_config = config or TraversalConfig()

        if not self.graph.has_node(start_table):
            raise ValueError(
                f"Table '{start_table}' does not exist in the metadata graph."
            )

        print(
            f"🚀 [PARALLEL] Initiating concurrent bidirectional tree crawl from '{start_table}'..."
        )

        upstream_task = self._sweep_direction(
            session, start_table, start_ids, "up", run_config
        )
        downstream_task = self._sweep_direction(
            session, start_table, start_ids, "down", run_config
        )

        upstream_records, downstream_records = await asyncio.gather(
            upstream_task, downstream_task
        )

        print("✅ [PARALLEL] Bidirectional sweep completed successfully.")

        response_model = TraversalSuccessResponse(
            start_node=start_table,
            initial_ids=start_ids,
            upstream_data=upstream_records,
            downstream_data=downstream_records,
        )
        return response_model.model_dump()

    async def _sweep_direction(
        self,
        session: AsyncSession,
        start_table: str,
        start_ids: List[Any],
        direction: Literal["up", "down"],
        config: TraversalConfig,
    ) -> Dict[str, TableData]:
        collected_tree_data: Dict[str, TableData] = {}
        queue = [(start_table, config.default_initial_column, start_ids, 0)]
        visited_nodes: Set[str] = set()

        while queue:
            current_table, filter_column, filter_values, depth = queue.pop(0)

            if current_table in visited_nodes:
                continue

            if config.max_depth is not None and depth > config.max_depth:
                collected_tree_data[current_table] = TableData(
                    name=current_table,
                    trace_status="skipped_by_config",
                    queried_with_column=filter_column,
                    queried_with_values=filter_values,
                )
                continue
            if config.block_list and current_table in config.block_list:
                collected_tree_data[current_table] = TableData(
                    name=current_table,
                    trace_status="skipped_by_config",
                    queried_with_column=filter_column,
                    queried_with_values=filter_values,
                )
                continue
            if (
                config.allow_list
                and current_table not in config.allow_list
                and current_table != start_table
            ):
                collected_tree_data[current_table] = TableData(
                    name=current_table,
                    trace_status="skipped_by_config",
                    queried_with_column=filter_column,
                    queried_with_values=filter_values,
                )
                continue

            visited_nodes.add(current_table)

            if not filter_values:
                collected_tree_data[current_table] = TableData(
                    name=current_table,
                    trace_status="empty_data",
                    queried_with_column=filter_column,
                    queried_with_values=[],
                )
                next_vals = []
            else:
                print(
                    f"🔍 [ASYNC {direction.upper()} - Depth {depth}] Querying '{current_table}'"
                )
                table_model = await self._execute_dynamic_query_to_model(
                    session, current_table, filter_column, filter_values
                )
                collected_tree_data[current_table] = table_model
                next_vals = (
                    "extracted"
                    if table_model.trace_status == "populated"
                    else []
                )

            if direction == "down":
                neighbors = list(self.graph.successors(current_table))
                for neighbor in neighbors:
                    if neighbor not in visited_nodes:
                        edge_data = self.graph.get_edge_data(
                            current_table, neighbor
                        )
                        if next_vals == "extracted":
                            current_model = collected_tree_data[current_table]
                            child_vals = list(
                                set(
                                    [
                                        row.get(edge_data["parent_pk"])
                                        for row in current_model.data
                                        if row.get(edge_data["parent_pk"])
                                        is not None
                                    ]
                                )
                            )
                        else:
                            child_vals = []
                        queue.append(
                            (
                                neighbor,
                                edge_data["child_fk"],
                                child_vals,
                                depth + 1,
                            )
                        )
            else:
                neighbors = list(self.graph.predecessors(current_table))
                for neighbor in neighbors:
                    if neighbor not in visited_nodes:
                        edge_data = self.graph.get_edge_data(
                            neighbor, current_table
                        )
                        if next_vals == "extracted":
                            current_model = collected_tree_data[current_table]
                            parent_vals = list(
                                set(
                                    [
                                        row.get(edge_data["child_fk"])
                                        for row in current_model.data
                                        if row.get(edge_data["child_fk"])
                                        is not None
                                    ]
                                )
                            )
                        else:
                            parent_vals = []
                        queue.append(
                            (
                                neighbor,
                                edge_data["parent_pk"],
                                parent_vals,
                                depth + 1,
                            )
                        )

        return collected_tree_data

    async def _execute_dynamic_query_to_model(
        self, session: AsyncSession, table: str, col: str, vals: List[Any]
    ) -> TableData:
        safe_vals = [
            str(v) if not isinstance(v, (str, int, float)) else v for v in vals
        ]
        bind_names = [f"val_{idx}" for idx in range(len(safe_vals))]
        placeholders = ", ".join([f":{name}" for name in bind_names])
        raw_query = f"SELECT * FROM {table} WHERE {col} IN ({placeholders})"
        param_map = dict(zip(bind_names, safe_vals))

        columns: List[str] = []

        try:
            result = await session.execute(text(raw_query), param_map)
            columns = list(result.keys())
            raw_rows = result.fetchall()

            if not raw_rows:
                return TableData(
                    name=table,
                    trace_status="empty_data",
                    queried_with_column=col,
                    queried_with_values=vals,
                    labels=columns,
                )

            rows_collection = [
                DataRow(row_data=dict(zip(columns, row))) for row in raw_rows
            ]

            return TableData(
                name=table,
                trace_status="populated",
                queried_with_column=col,
                queried_with_values=vals,
                row_count=len(rows_collection),
                labels=columns,
                data=rows_collection,
            )

        except Exception as driver_err:
            print(
                f"⚠️ [{table.upper()}] Query mismatch detected ({driver_err}). Marking branch node tracker as empty."
            )
            return TableData(
                name=table,
                trace_status="empty_data",
                queried_with_column=col,
                queried_with_values=vals,
                labels=columns,
                row_count=0,
                data=[],
            )