"""Registry / world-graph tests: block assignment, chains, anchor paths.

These validate the *registry declaration*, not the data: a bad graph must be
caught at build time so generated SQL never points at a missing table.  Data
holes themselves are never validated — they are reported at query time.
"""

from __future__ import annotations

import pytest

from learning_platform.agentic_ops.reporting.blocks import build_default_world
from learning_platform.agentic_ops.reporting.core.rp_registry import (
    RegistryError,
    anchor_join_path,
    build_world,
    chain_for_table,
    chain_for_target,
    validate_world,
)
from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    ScopeAnchor,
    TableSpec,
    fk_link,
)

_BLOCK_NAMES = {
    "course_legacy",
    "pipeline",
    "book",
    "study_plan",
    "content",
    "agent_outputs",
}


def _block(table_names: list[str]) -> BlockSpec:
    return BlockSpec(
        name=f"block_{'_'.join(table_names)}",
        table_names=table_names,
        anchors={"global": ScopeAnchor(table=None, predicate="1=1")},
    )


def test_default_world_builds_and_validates() -> None:
    world = build_default_world()
    assert set(world.blocks) == _BLOCK_NAMES
    assert len(world.tables) == 37
    assert world.tables["lp_documents"].is_root
    assert world.tables["documents"].is_root
    assert world.tables["lp_document_process"].is_root


def test_every_lp_orm_table_is_covered() -> None:
    from learning_platform.infrastructure.persistence.models import Base

    from learning_platform.agentic_ops.reporting.core.rp_registry import (
        _LP_EXCLUDED_TABLES,
    )

    world = build_default_world()
    registered = {t for t in Base.metadata.tables if t.startswith("lp_")}
    missing = sorted(registered - set(world.tables))
    assert missing == sorted(_LP_EXCLUDED_TABLES)
    for table in sorted(registered - _LP_EXCLUDED_TABLES):
        blocks = [b for b in world.blocks.values() if table in b.table_names]
        assert len(blocks) == 1, f"{table} assigned to {len(blocks)} blocks"


def test_every_table_has_exactly_one_primary_parent() -> None:
    world = build_default_world()
    for name in world.tables:
        chain = chain_for_table(world, name)
        assert chain[-1] == name
        assert chain[0] == name or world.tables[chain[0]].is_root or not chain
        assert chain[0] in {"documents", "courses", "lp_documents", "lp_document_process"}


def test_chain_for_target_flashcards_covers_whole_write_path() -> None:
    world = build_default_world()
    assert chain_for_target(world, "lp_agent_flashcards") == [
        "lp_document_process",
        "lp_documents",
        "lp_book_chapter",
        "lp_book_lesson",
        "lp_agent_flashcards",
    ]


def test_chain_for_table_lp_document_images() -> None:
    world = build_default_world()
    assert chain_for_table(world, "lp_document_images") == [
        "lp_documents",
        "lp_document_images",
    ]


def test_anchor_join_path_legacy_documents_to_courses() -> None:
    world = build_default_world()
    steps = anchor_join_path(world, ["documents"], "courses")
    assert steps is not None
    # documents <- course_documents (down), then course_documents -> courses (up)
    assert [neighbor for _link, neighbor, _dir in steps] == [
        "course_documents",
        "courses",
    ]


def test_anchor_join_path_lp_process_to_lp_documents() -> None:
    world = build_default_world()
    steps = anchor_join_path(world, ["lp_document_process"], "lp_documents")
    assert steps is not None
    assert steps[0][2] == "down"
    assert steps[0][1] == "lp_documents"


def test_anchor_join_path_unreachable_returns_none() -> None:
    world = build_default_world()
    assert anchor_join_path(world, ["documents"], "lp_document_process") is None


def test_build_world_rejects_unknown_parent() -> None:
    spec = TableSpec(name="a", links=[fk_link("a->ghost", "a", "ghost", "g_id")])
    with pytest.raises(RegistryError):
        build_world(blocks=[_block(["a"])], tables={"a": spec})


def test_build_world_rejects_primary_cycle() -> None:
    spec_a = TableSpec(name="a", links=[fk_link("a->b", "a", "b", "b_id")])
    spec_b = TableSpec(name="b", links=[fk_link("b->a", "b", "a", "a_id")])
    with pytest.raises(RegistryError):
        build_world(
            blocks=[_block(["a", "b"])],
            tables={"a": spec_a, "b": spec_b},
        )


def test_build_world_rejects_duplicate_block_membership() -> None:
    spec = TableSpec(name="a")
    with pytest.raises(RegistryError):
        build_world(
            blocks=[_block(["a"]), _block(["a", "b"])],
            tables={"a": spec, "b": TableSpec(name="b")},
        )


def test_build_world_rejects_unassigned_table() -> None:
    spec = TableSpec(name="a")
    with pytest.raises(RegistryError):
        build_world(blocks=[], tables={"a": spec})


def test_validate_world_requires_lp_documents_root() -> None:
    world = build_default_world()
    world.tables["lp_documents"].is_root = False
    with pytest.raises(RegistryError):
        validate_world(world)
