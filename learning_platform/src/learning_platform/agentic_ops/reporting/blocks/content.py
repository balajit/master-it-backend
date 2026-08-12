"""Content reporting block: concepts, knowledge graphs, and annotations."""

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
        name="lp_concepts",
        links=[
            fk_link(
                "lp_concepts.document_id->lp_documents.id",
                "lp_concepts",
                "lp_documents",
                "document_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_concept_relationships",
        links=[
            fk_link(
                "lp_concept_relationships.source_concept_id->lp_concepts.id",
                "lp_concept_relationships",
                "lp_concepts",
                "source_concept_id",
            ),
            fk_link(
                "lp_concept_relationships.document_id->lp_documents.id",
                "lp_concept_relationships",
                "lp_documents",
                "document_id",
            ),
            fk_link(
                "lp_concept_relationships.target_concept_id->lp_concepts.id",
                "lp_concept_relationships",
                "lp_concepts",
                "target_concept_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_knowledge_graphs",
        links=[
            fk_link(
                "lp_knowledge_graphs.document_id->lp_documents.id",
                "lp_knowledge_graphs",
                "lp_documents",
                "document_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_graph_nodes",
        links=[
            fk_link(
                "lp_graph_nodes.graph_id->lp_knowledge_graphs.id",
                "lp_graph_nodes",
                "lp_knowledge_graphs",
                "graph_id",
            ),
            fk_link(
                "lp_graph_nodes.unit_id->lp_learning_units.id",
                "lp_graph_nodes",
                "lp_learning_units",
                "unit_id",
            ),
            fk_link(
                "lp_graph_nodes.concept_id->lp_concepts.id",
                "lp_graph_nodes",
                "lp_concepts",
                "concept_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_graph_edges",
        links=[
            fk_link(
                "lp_graph_edges.source_node_id->lp_graph_nodes.id",
                "lp_graph_edges",
                "lp_graph_nodes",
                "source_node_id",
            ),
            fk_link(
                "lp_graph_edges.graph_id->lp_knowledge_graphs.id",
                "lp_graph_edges",
                "lp_knowledge_graphs",
                "graph_id",
            ),
            fk_link(
                "lp_graph_edges.target_node_id->lp_graph_nodes.id",
                "lp_graph_edges",
                "lp_graph_nodes",
                "target_node_id",
            ),
        ],
    ),
    TableSpec(
        name="lp_annotations",
        links=[
            fk_link(
                "lp_annotations.document_id->lp_documents.id",
                "lp_annotations",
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
    name="content",
    table_names=[table.name for table in TABLES],
    anchors=ANCHORS,
)
