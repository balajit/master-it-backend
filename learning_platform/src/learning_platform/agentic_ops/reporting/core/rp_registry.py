"""Registry: assemble and validate the reporting world.

A ``ReportWorld`` is built from block declarations (``BlockSpec``) and table
declarations (``TableSpec``).  This module validates graph integrity (acyclic,
single primary parent, root-reachable, full ``lp_*`` coverage) and exposes the
DAG primitives the SQL generator needs: the root->table chain, and the LEFT
JOIN path that reaches a scope anchor from an arbitrary seed table set.
"""

from __future__ import annotations

from collections import deque

from learning_platform.agentic_ops.reporting.rp_models import (
    BlockSpec,
    LinkSpec,
    ReportWorld,
    TableSpec,
)

# ``lp_*`` tables that exist in the ORM metadata but are deliberately not part
# of study-plan creation reporting.
_LP_EXCLUDED_TABLES = frozenset(
    {
        # diagnostics/undo bookkeeping — not reportable study-plan data
        "lp_roll_back_agent_action",
        # course-content shelf grouping — a container, not reporting data
        "lp_book_shelf",
        "lp_book_shelf_documents",
    }
)

AnchorStep = tuple[LinkSpec, str, str]
"""A LEFT JOIN step: (link, neighbor_table, direction). direction is 'up' or 'down'."""


class RegistryError(ValueError):
    """Raised when the reporting registry is invalid."""


def build_world(
    *,
    blocks: list[BlockSpec],
    tables: dict[str, TableSpec],
) -> ReportWorld:
    """Assemble a validated world from block + table declarations."""
    world = ReportWorld(tables=tables, blocks={block.name: block for block in blocks})
    validate_world(world)
    return world


def validate_world(world: ReportWorld) -> None:
    """Validate graph integrity and coverage.  Raises ``RegistryError``."""
    tables = world.tables
    blocks = world.blocks

    block_of: dict[str, str] = {}
    for block_name, block in blocks.items():
        for table_name in block.table_names:
            if table_name not in tables:
                raise RegistryError(
                    f"block '{block_name}' references unknown table '{table_name}'"
                )
            if table_name in block_of:
                raise RegistryError(
                    f"table '{table_name}' is declared in more than one block "
                    f"('{block_of[table_name]}' and '{block_name}')"
                )
            block_of[table_name] = block_name

    unassigned = [name for name in tables if name not in block_of]
    if unassigned:
        raise RegistryError(f"tables not assigned to any block: {sorted(unassigned)}")

    for table_name, spec in tables.items():
        for link in spec.links:
            if link.parent_table not in tables:
                raise RegistryError(
                    f"table '{table_name}' links to unknown parent '{link.parent_table}'"
                )
        names = [link.relation_name for link in spec.links]
        if len(names) != len(set(names)):
            raise RegistryError(f"table '{table_name}' has duplicate relation names: {names}")

    for table_name in tables:
        _walk_primary_chain(world, table_name)

    _check_lp_coverage(world)

    _check_lp_documents_root(world)


def chain_for_table(world: ReportWorld, table_name: str) -> list[str]:
    """Return the root->table path following primary links.

    A chain root is a table with no primary link or a declared ``is_root``
    (``lp_documents`` is the effective root of the ``lp_*`` chains; the
    ``lp_document_process`` path-link is treated as an ancillary relation).
    """
    names: list[str] = []
    current = table_name
    seen: set[str] = set()
    while current not in seen:
        seen.add(current)
        names.append(current)
        spec = world.tables[current]
        if spec.is_root or spec.primary_link is None:
            break
        current = spec.primary_link.parent_table
    names.reverse()
    return names


def chain_tables(world: ReportWorld, table_name: str) -> list[TableSpec]:
    """Return ``TableSpec`` objects for ``chain_for_table``."""
    return [world.tables[name] for name in chain_for_table(world, table_name)]


def root_of_chain(world: ReportWorld, table_name: str) -> str:
    """Return the first (root) table name of a table's primary chain."""
    return chain_for_table(world, table_name)[0]


def anchor_join_path(
    world: ReportWorld,
    seed_tables: list[str],
    anchor_table: str | None,
) -> list[AnchorStep]:
    """Return LEFT JOIN steps from the seed tables to the anchor table.

    Returns an empty list when the anchor is already present in the seed or
    when there is no anchor.  Returns ``None`` when the anchor is unreachable
    (the scoped report must fall back to ``1=0``).
    """
    if anchor_table is None or anchor_table in seed_tables:
        return []

    adj_up: dict[str, list[tuple[str, LinkSpec]]] = {}
    adj_down: dict[str, list[tuple[str, LinkSpec]]] = {}
    for spec in world.tables.values():
        for link in spec.links:
            if link.child_table == link.parent_table:
                continue
            adj_up.setdefault(link.child_table, []).append((link.parent_table, link))
            adj_down.setdefault(link.parent_table, []).append((link.child_table, link))

    visited: set[str] = set(seed_tables)
    prev: dict[str, tuple[str, LinkSpec, str]] = {}
    queue: deque[str] = deque(sorted(seed_tables))

    while queue:
        node = queue.popleft()
        for neighbor, link in adj_up.get(node, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                prev[neighbor] = (node, link, "up")
                queue.append(neighbor)
        for neighbor, link in adj_down.get(node, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                prev[neighbor] = (node, link, "down")
                queue.append(neighbor)
        if anchor_table in visited:
            break

    if anchor_table not in visited:
        return None

    steps: list[AnchorStep] = []
    current = anchor_table
    while current in prev:
        node, link, direction = prev[current]
        steps.append((link, current, direction))
        current = node
    steps.reverse()
    return steps


def chain_for_target(world: ReportWorld, target_table: str) -> list[str]:
    """Return the root->target primary chain for a diagnostic report.

    Unlike ``chain_for_table`` (which keeps ``lp_documents`` as the chain
    root), diagnostics start at ``lp_document_process`` for ``lp_*`` targets so
    the walk covers the full production write path.
    """
    names: list[str] = []
    current = target_table
    seen: set[str] = set()
    while current not in seen:
        seen.add(current)
        names.append(current)
        spec = world.tables[current]
        link = spec.primary_link
        if link is None:
            break
        current = link.parent_table
    names.reverse()
    return names


def tables_in_block(world: ReportWorld, block_name: str) -> list[str]:
    """Return the tables declared by one block."""
    block = world.blocks[block_name]
    return list(block.table_names)


def block_for_table(world: ReportWorld, table_name: str) -> str:
    """Return the name of the block that owns a table."""
    for block_name, block in world.blocks.items():
        if table_name in block.table_names:
            return block_name
    raise RegistryError(f"table '{table_name}' is not declared in any block")


def all_table_names(world: ReportWorld) -> list[str]:
    """Return every registered table in declaration order."""
    return list(world.tables.keys())


def _walk_primary_chain(world: ReportWorld, table_name: str) -> None:
    """Follow primary links up; fail on cycles or dangling parents."""
    seen: set[str] = set()
    current = table_name
    while current not in seen:
        spec = world.tables.get(current)
        if spec is None:
            raise RegistryError(f"primary chain references unknown table '{current}'")
        seen.add(current)
        if spec.is_root or spec.primary_link is None:
            return
        current = spec.primary_link.parent_table
    raise RegistryError(f"primary parent cycle detected in chain: {sorted(seen)}")


def _check_lp_coverage(world: ReportWorld) -> None:
    """Every registered ``lp_*`` ORM table must be part of the world."""
    try:
        from learning_platform.infrastructure.persistence.models import Base
    except ImportError:  # pragma: no cover - models are always importable
        return
    registered = {name for name in Base.metadata.tables if name.startswith("lp_")}
    missing = sorted(registered - set(world.tables) - _LP_EXCLUDED_TABLES)
    if missing:
        raise RegistryError(f"registered lp_* tables missing from registry: {missing}")


def _check_lp_documents_root(world: ReportWorld) -> None:
    """``lp_documents`` must be declared as a chain root (design contract)."""
    spec = world.tables.get("lp_documents")
    if spec is not None and not spec.is_root:
        raise RegistryError("'lp_documents' must be declared with is_root=True")
