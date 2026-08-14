import json
import logging
from typing import Any, Dict, List, Literal, Optional, Union
import networkx as nx
from pydantic import BaseModel, Field, RootModel
from sqlalchemy import create_engine

# Import your manager class
from learning_platform.agentic_ops.mcp_server.sql_metadata_gen import SQLMetadataManager

# ==========================================
# PYDANTIC SCHEMAS
# ==========================================


class MetadataEdge(BaseModel):
    """Schema for validating raw graph edge rows from SQLMetadataManager."""

    parent: str
    child: str
    child_fk: str
    parent_pk: str


class VerifiedReportResponse(BaseModel):
    """Schema for a successful data triage verification lifecycle."""

    status: Literal["verified"] = "verified"
    data: Dict[str, List[Dict[str, Any]]]


class BrokenReportResponse(BaseModel):
    """Schema for an interrupted or failed triage tracking loop."""

    status: Literal["broken"] = "broken"
    error: Optional[str] = None
    broken_at_node: Optional[str] = None
    partial_data: Optional[Dict[str, List[Dict[str, Any]]]] = None


TriageReportOutput = Union[VerifiedReportResponse, BrokenReportResponse]

# ==========================================
# SERVICE IMPLEMENTATION
# ==========================================


class TriageReportingService:
    def __init__(self, db_connection: Any):
        self.db = db_connection
        self.graph = nx.DiGraph()
        self.metadata_manager = SQLMetadataManager(self.db)

    def boot_up(self):
        """Fetches layout data using the manager and constructs the network tree graph."""
        raw_edges = self.metadata_manager.get_active_edges()

        # Validate incoming array of edges via Pydantic RootModel list validation
        validated_edges = RootModel[List[MetadataEdge]](raw_edges).root
        self._build_graph_from_meta(validated_edges)

    def _build_graph_from_meta(self, edges: List[MetadataEdge]):
        self.graph.clear()
        for edge in edges:
            self.graph.add_edge(
                edge.parent,
                edge.child,
                child_fk=edge.child_fk,
                parent_pk=edge.parent_pk,
            )
        print(f"📊 Tree graph prepared with {self.graph.number_of_nodes()} table nodes.")

    def generate_triage_report(
        self, start_table: str, target_table: str, initial_filters: Dict[str, List[Any]]
    ) -> Dict[str, Any]:
        """Finds paths dynamically and executes sequential queries."""

        # Guard: Pre-populate requested lookup target markers to guarantee graph stability
        if not self.graph.has_node(start_table):
            self.graph.add_node(start_table)
        if not self.graph.has_node(target_table):
            self.graph.add_node(target_table)

        try:
            path = nx.shortest_path(self.graph, source=start_table, target=target_table)
        except nx.NetworkXNoPath:
            return BrokenReportResponse(
                error=f"No relational path found between {start_table} and {target_table}"
            ).model_dump()

        collected_context = initial_filters
        full_report: Dict[str, List[Dict[str, Any]]] = {}

        for i in range(len(path)):
            current_table = path[i]

            rows = self._execute_dynamic_query(current_table, collected_context)
            full_report[current_table] = rows

            if not rows:
                return BrokenReportResponse(
                    broken_at_node=current_table,
                    partial_data=full_report,
                ).model_dump()

            if i < len(path) - 1:
                next_table = path[i + 1]
                edge_data = self.graph.get_edge_data(current_table, next_table)

                # Dynamic Check: Fallback safely if implicit/unmapped traversal boundaries occur
                if not edge_data:
                    return BrokenReportResponse(
                        error=f"Broken metadata link sequence between {current_table} and {next_table}",
                        partial_data=full_report,
                    ).model_dump()

                parent_pk = edge_data["parent_pk"]
                child_fk = edge_data["child_fk"]

                next_query_ids = list(set([row[parent_pk] for row in rows if row.get(parent_pk)]))
                collected_context = {child_fk: next_query_ids}

        return VerifiedReportResponse(data=full_report).model_dump()

    def _execute_dynamic_query(
        self, table: str, filters: Dict[str, List[Any]]
    ) -> List[Dict[str, Any]]:
        cursor = self.db.cursor()
        for col, vals in filters.items():
            if not vals:
                return []
            placeholders = ", ".join(["%s"] * len(vals))
            query = f"SELECT * FROM {table} WHERE {col} IN ({placeholders})"
            cursor.execute(query, tuple(vals))

            # Fixes driver/wrapper unpacking errors by safely parsing column headers
            columns = [
                desc[0] if isinstance(desc, (tuple, list)) else getattr(desc, "name", desc)
                for desc in cursor.description
            ]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        return []

    def print_table_hierarchy(self):
        """Prints the database table structure safely, breaking circular relationship loops."""
        print("\n🌳 --- System Table Relationship Hierarchy ---")
        if not self.graph or self.graph.number_of_nodes() == 0:
            print("⚠️ The graph is currently empty. Run boot_up() first!")
            return

        # Find real roots (nodes with no parents)
        roots = [node for node in self.graph.nodes() if self.graph.in_degree(node) == 0]

        # Fallback if the entire graph is one massive loop sequence
        if not roots:
            roots = sorted(list(self.graph.nodes()))[:1]

        # Use a stack for iterative depth-first traversal (avoids recursion limits)
        # Stack items: (node_name, visual_prefix_string, is_last_child_flag, set_of_ancestors)
        stack = []
        for i, root in enumerate(reversed(roots)):
            stack.append((root, "", i == 0, set()))

        while stack:
            node, prefix, is_last, ancestors = stack.pop()

            # Print the current node
            marker = "└── " if is_last else "├── "
            # Append a loop marker indicator if we hit a cycle break boundary
            loop_alert = " 🔄 (Circular Loop detected)" if node in ancestors else ""
            print(f"{prefix}{marker}{node}{loop_alert}")

            if node in ancestors:
                continue  # Break the loop branch here and move to next node

            # Setup tracking markers for children
            next_prefix = prefix + ("    " if is_last else "│   ")
            new_ancestors = ancestors | {node}

            children = list(self.graph.successors(node))
            for i, child in enumerate(reversed(children)):
                last_child = i == 0
                stack.append((child, next_prefix, last_child, new_ancestors))

        print("----------------------------------------------\n")


# ==========================================
# EXECUTION ENTRY POINT
# ==========================================
if __name__ == "__main__":
    DATABASE_URL = (
        "postgresql://postgres_user:secure_password_here@localhost:5433/learning_platform_testing"
    )
    engine = create_engine(DATABASE_URL)

    print("🔌 Extracting raw connection from SQLAlchemy engine...")

    with engine.raw_connection() as raw_db_connection:
        triage_service = TriageReportingService(raw_db_connection)

        try:
            triage_service.boot_up()

            print("\n--- Starting Active Triage Request ---")
            report = triage_service.generate_triage_report(
                start_table="lp_documents",
                target_table="lp_user_flashcards",
                initial_filters={"id": [1]},
            )

            print("\n--- Execution Report Results ---")
            print(json.dumps(report, indent=2, default=str))
            triage_service.print_table_hierarchy()

        except Exception as e:
            logging.error("Triage service encountered a failure", exc_info=True)
