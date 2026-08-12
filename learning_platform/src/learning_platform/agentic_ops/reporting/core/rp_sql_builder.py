"""Deterministic per-table SQL emission for the reporting world.

Each table gets one reviewable file (``sql/<block>/<table>.sql``) containing
SQL-comment delimited sections.  The walker reads the sections back from disk
and executes them with bound key sets, so what is reviewed is what runs.

Sections::

    -- === global_count ===
    -- === global_rows ===
    -- === global_null_stats ===     (only when the table has required columns)
    -- === gaps ===                  (only when the table has links)
    -- === scoped_seed:<scope> ===   (only for the block anchor of that scope)
    -- === scoped_keys:<scope> ===   (key-source query for scoped tables)
    -- === scoped_count:<scope> ===
    -- === scoped_rows:<scope> ===
    -- === scoped_null_stats:<scope> ===

Scoping is driven by a per-scope key plan: each table's in-scope primary keys
are computed by a single ``scoped_keys`` hop (down: ``child.fk IN
(:parent_keys)``; up: join to the restricted child) or seeded directly from the
block anchor.  Count/rows/null-stats then restrict by ``pk IN (:table_keys)``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from learning_platform.agentic_ops.reporting.core.rp_registry import (
    RegistryError,
    anchor_join_path,
)
from learning_platform.agentic_ops.reporting.rp_models import (
    LinkSpec,
    ReportWorld,
    ScopeAnchor,
    ScopeKind,
    TableSpec,
    is_binary_column,
    join_expr,
    normalize_uuid_expr,
    predicate_is_trivial,
    qcol,
)

# Bump when the SQL *emission semantics* change (section layout, key-source
# shape, dash-normalisation).  The marker fingerprint combines this with the
# registry, so stale on-disk SQL is regenerated at startup.
GENERATOR_VERSION = "2"

SCOPED_KINDS: tuple[ScopeKind, ...] = ("course", "document")

# Row-sample caps: 10 rows is the default sample size; asking for details
# (``include_rows``) raises the sample to 100.
DEFAULT_SAMPLE_LIMIT = 10
DETAILS_SAMPLE_LIMIT = 100

_SECTION_MARKER = "-- === {name} ===\n"


@dataclass(frozen=True)
class SeedSource:
    """Table is the block's anchor; keys come from its predicate."""

    anchor: ScopeAnchor


@dataclass(frozen=True)
class EmptySource:
    """Block anchor is missing/trivial-false; the table is out of scope."""


@dataclass(frozen=True)
class UnrestrictedSource:
    """Block anchor is trivial-true; the table behaves like global scope."""


@dataclass(frozen=True)
class DownSource:
    """Table is restricted by its own column via its parent's keys."""

    link: LinkSpec
    parent_table: str


@dataclass(frozen=True)
class UpSource:
    """Table is restricted by a restricted child table's keys (join)."""

    link: LinkSpec
    child_table: str


KeySource = SeedSource | EmptySource | UnrestrictedSource | DownSource | UpSource


def adapt_parent_keys(keys: list[object], link: LinkSpec) -> list[object]:
    """Make parent keys match the child column format.

    UUID-normalised value links compare a VARCHAR child column (dashed uuid)
    against a uuid parent key.  SQLite stores uuid columns dash-less hex and
    PostgreSQL returns them dashed; dashing hex keys makes the plain
    ``IN (:parent_keys)`` comparison correct on either engine.
    """
    if link.parent_cast != "text":
        return list(keys)
    return [_uuid_dashed(key) for key in keys]


def _uuid_dashed(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if not isinstance(value, str):
        return value
    hexish = value.replace("-", "")
    if len(hexish) == 32 and all(char in "0123456789abcdefABCDEF" for char in hexish):
        core = hexish.lower()
        return f"{core[0:8]}-{core[8:12]}-{core[12:16]}-{core[16:20]}-{core[20:32]}"
    return value


def build_key_plan(world: ReportWorld, scope_kind: ScopeKind) -> dict[str, KeySource]:
    """Return each table's scoped key source for one scope kind.

    Tables hang off their block's anchor: the anchor is seeded by its
    predicate, ancestors above it are reached via up-hops, everything else via
    its primary link (matching the old chain+anchor-path semantics).
    """
    if scope_kind == "global":
        return {}
    plan: dict[str, KeySource] = {}
    for block in world.blocks.values():
        anchor = block.anchors.get(scope_kind)
        if anchor is None or anchor.table is None or predicate_is_trivial(anchor.predicate):
            source: KeySource
            if anchor is not None and anchor.predicate.strip() == "1=1":
                source = UnrestrictedSource()
            else:
                source = EmptySource()
            for name in block.table_names:
                plan[name] = source
            continue

        plan[anchor.table] = SeedSource(anchor=anchor)
        for root in _chain_roots(world, block.table_names):
            if root == anchor.table:
                continue
            path = anchor_join_path(world, [root], anchor.table)
            if path is None:
                plan.setdefault(root, EmptySource())
                continue
            nodes = [root] + [node for _, node, _ in path]
            links = [link for link, _, _ in path]
            prev = anchor.table
            for index in range(len(nodes) - 2, -1, -1):
                target = nodes[index]
                link = links[index]
                if link.parent_table == prev:
                    plan.setdefault(target, DownSource(link=link, parent_table=prev))
                else:
                    plan.setdefault(target, UpSource(link=link, child_table=prev))
                prev = target

        for name in _topo_tables(world, block.table_names):
            if name in plan:
                continue
            spec = world.tables[name]
            primary = spec.primary_link
            if primary is None or spec.is_root:
                plan[name] = EmptySource()
            else:
                _require_pk_parent(world, primary)
                plan[name] = DownSource(link=primary, parent_table=primary.parent_table)
    return plan


def table_file_path(
    *,
    world: ReportWorld,
    block_name: str,
    table_name: str,
    sql_root: Path,
) -> Path:
    """Return the on-disk path of one table's SQL file."""
    return sql_root / block_name / f"{table_name}.sql"


def parse_sections(sql_text: str) -> dict[str, str]:
    """Split a table file into ``{section_name: sql}``."""
    sections: dict[str, str] = {}
    current: str | None = None
    body: list[str] = []
    for line in sql_text.splitlines():
        match = re.match(r"^-- === (\S+) ===\s*$", line)
        if match:
            if current is not None:
                sections[current] = "\n".join(body).strip()
            current = match.group(1)
            body = []
        elif current is not None:
            body.append(line)
    if current is not None:
        sections[current] = "\n".join(body).strip()
    return sections


def generate_table_sql(
    *,
    world: ReportWorld,
    block_name: str,
    table_name: str,
) -> str:
    """Emit the full per-table SQL file for one table."""
    table = world.tables[table_name]
    parts: list[str] = [_file_header(world, block_name, table_name)]

    parts.append(_section("global_count", _global_count_sql(table)))
    parts.append(_section("global_rows", _global_rows_sql(table)))
    if table.required_columns:
        parts.append(_section("global_null_stats", _global_null_stats_sql(table)))
    if table.links:
        parts.append(_section("gaps", _gaps_sql(world, table)))

    for scope_kind in SCOPED_KINDS:
        plan = build_key_plan(world, scope_kind)
        source = plan[table_name]
        if isinstance(source, SeedSource):
            parts.append(
                _section(f"scoped_seed:{scope_kind}", _scoped_seed_sql(table, source.anchor))
            )
            where = _key_in(table, source)
        elif isinstance(source, UnrestrictedSource):
            parts.append(_section(f"scoped_seed:{scope_kind}", _scoped_seed_1_1_sql(table)))
            where = "1=1"
        elif isinstance(source, EmptySource):
            where = "1=0"
        else:
            parts.append(
                _section(
                    f"scoped_keys:{scope_kind}",
                    _scoped_keys_sql(world, table, source, plan),
                )
            )
            where = _key_in(table, source)

        parts.append(_section(f"scoped_count:{scope_kind}", _scoped_count_sql(table, where)))
        parts.append(_section(f"scoped_rows:{scope_kind}", _scoped_rows_sql(table, where)))
        if table.required_columns:
            parts.append(
                _section(f"scoped_null_stats:{scope_kind}", _scoped_null_stats_sql(table, where))
            )

    return "\n\n".join(parts) + "\n"


def expected_sections(
    *,
    world: ReportWorld,
    block_name: str,
    table_name: str,
) -> set[str]:
    """Return the section names a table file must contain."""
    table = world.tables[table_name]
    names: set[str] = {"global_count", "global_rows"}
    if table.required_columns:
        names.add("global_null_stats")
    if table.links:
        names.add("gaps")
    for scope_kind in SCOPED_KINDS:
        source = build_key_plan(world, scope_kind)[table_name]
        names.update(
            {
                f"scoped_count:{scope_kind}",
                f"scoped_rows:{scope_kind}",
            }
        )
        if table.required_columns:
            names.add(f"scoped_null_stats:{scope_kind}")
        if isinstance(source, (SeedSource, UnrestrictedSource)):
            names.add(f"scoped_seed:{scope_kind}")
        elif isinstance(source, (DownSource, UpSource)):
            names.add(f"scoped_keys:{scope_kind}")
    return names


def expected_binds(
    *,
    world: ReportWorld,
    block_name: str,
    table_name: str,
    section_name: str,
) -> set[str]:
    """Return the ``:name`` binds a generated section must reference."""
    block = world.blocks[block_name]
    if section_name in ("global_count", "global_null_stats", "gaps"):
        return set()
    if section_name == "global_rows":
        return {":limit", ":offset"}
    if not section_name.startswith("scoped_"):
        raise ValueError(f"unknown section '{section_name}'")

    scope_part, _, scope_label = section_name.partition(":")
    scope_kind: ScopeKind = scope_label  # type: ignore[assignment]
    kind = scope_part.removeprefix("scoped_")
    source = build_key_plan(world, scope_kind)[table_name]

    if kind == "seed":
        anchor = block.anchors.get(scope_kind)
        if anchor is None:
            return set()
        return {f":{name}" for name in anchor.params}
    if kind == "keys":
        if isinstance(source, DownSource):
            return {":parent_keys"}
        if isinstance(source, UpSource):
            return {":child_keys"}
        return set()
    if kind in ("count", "null_stats"):
        if isinstance(source, (EmptySource, UnrestrictedSource)):
            return set()
        return {":table_keys"}
    if kind == "rows":
        base = {":limit", ":offset"}
        if isinstance(source, (EmptySource, UnrestrictedSource)):
            return base
        return base | {":table_keys"}
    raise ValueError(f"unknown section '{section_name}'")


def generate_all(world: ReportWorld, sql_root: Path) -> list[Path]:
    """Generate and write every table file.  Returns the written paths."""
    written: list[Path] = []
    for block_name, block in world.blocks.items():
        for table_name in block.table_names:
            path = table_file_path(
                world=world,
                block_name=block_name,
                table_name=table_name,
                sql_root=sql_root,
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                generate_table_sql(world=world, block_name=block_name, table_name=table_name),
                encoding="utf-8",
            )
            written.append(path)
    return written


# ── emission helpers ──────────────────────────────────────────────────────


def _section(name: str, sql: str) -> str:
    return f"{_SECTION_MARKER.format(name=name)}{sql}"


def _key_in(table: TableSpec, source: KeySource) -> str:
    return f"{qcol(table.name, _scope_key_column(table, source))} IN (:table_keys)"


def _scope_key_column(table: TableSpec, source: KeySource) -> str:
    """Column a table's scoped membership is expressed by.

    Normal tables are keyed by their primary key.  Junction tables (composite
    PK, e.g. ``course_documents``) have no single ``id``; their scope is the
    FK column of the down-link, which uniquely determines membership for that
    scope kind.
    """
    if isinstance(source, DownSource) and table.is_junction:
        return source.link.child_column
    return table.pk


def _global_count_sql(table: TableSpec) -> str:
    return f"SELECT COUNT(*) AS count\nFROM {table.name}\nWHERE 1=1"


def _global_rows_sql(table: TableSpec) -> str:
    return (
        f"{_row_select_clause(table)}\nFROM {table.name}\nWHERE 1=1\nLIMIT :limit OFFSET :offset"
    )


def _global_null_stats_sql(table: TableSpec) -> str:
    return _null_stats_sql(table, "1=1")


def _scoped_seed_sql(table: TableSpec, anchor: ScopeAnchor) -> str:
    return (
        f"SELECT {qcol(table.name, table.pk)} AS table_keys\n"
        f"FROM {table.name}\n"
        f"WHERE {anchor.predicate}"
    )


def _scoped_seed_1_1_sql(table: TableSpec) -> str:
    return f"SELECT {qcol(table.name, table.pk)} AS table_keys\nFROM {table.name}\nWHERE 1=1"


def _scoped_keys_sql(
    world: ReportWorld,
    table: TableSpec,
    source: KeySource,
    plan: dict[str, KeySource],
) -> str:
    if isinstance(source, DownSource):
        notes = [f"-- parent: {source.parent_table}"]
        if source.link.parent_cast == "text":
            notes.append("-- parent keys are uuid-dashed to match the text child column")
        return (
            "\n".join(notes) + "\n"
            f"SELECT {qcol(table.name, _scope_key_column(table, source))}\n"
            f"FROM {table.name}\n"
            f"WHERE {qcol(table.name, source.link.child_column)} IN (:parent_keys)"
        )
    if isinstance(source, UpSource):
        child = world.tables[source.link.child_table]
        child_key = _scope_key_column(child, plan[source.link.child_table])
        return (
            f"-- child: {source.link.child_table}\n"
            f"SELECT {qcol(table.name, table.pk)}\n"
            f"FROM {table.name}\n"
            f"JOIN {source.link.child_table} ON {join_expr(source.link)}\n"
            f"WHERE {qcol(child.name, child_key)} IN (:child_keys)"
        )
    raise RegistryError(f"table '{table.name}' has no key-source query for {source!r}")


def _scoped_count_sql(table: TableSpec, where: str) -> str:
    return f"SELECT COUNT(*) AS count\nFROM {table.name}\nWHERE {where}"


def _scoped_rows_sql(table: TableSpec, where: str) -> str:
    return (
        f"{_row_select_clause(table)}\n"
        f"FROM {table.name}\n"
        f"WHERE {where}\n"
        "LIMIT :limit OFFSET :offset"
    )


def _scoped_null_stats_sql(table: TableSpec, where: str) -> str:
    return _null_stats_sql(table, where)


def _null_stats_sql(table: TableSpec, where: str) -> str:
    parts: list[str] = []
    for column in table.required_columns:
        ref = qcol(table.name, column)
        parts.append(
            "SELECT "
            f"'{column}' AS column_name,\n"
            "       SUM(CASE WHEN "
            f"{ref} IS NULL THEN 1 ELSE 0 END) AS null_count,\n"
            "       SUM(CASE WHEN "
            f"CAST({ref} AS TEXT) = '' THEN 1 ELSE 0 END) "
            "AS empty_string_count\n"
            f"FROM {table.name}\n"
            f"WHERE {where}"
        )
    return "\nUNION ALL\n".join(parts)


def _gaps_sql(world: ReportWorld, table: TableSpec) -> str:
    parts: list[str] = []
    for link in table.links:
        alias = _orphan_alias(link.parent_table)
        parts.append(
            "SELECT "
            f"'{link.relation_name}' AS relation_name,\n"
            f"'{table.name}' AS child_table,\n"
            f"'{link.parent_table}' AS parent_table,\n"
            "COUNT(*) AS orphan_count\n"
            f"FROM {table.name}\n"
            f"LEFT JOIN {link.parent_table} AS {alias} ON {_aliased_join_expr(link, alias)}\n"
            f"WHERE {alias}.{link.parent_column} IS NULL"
        )
    return "\nUNION ALL\n".join(parts)


def _aliased_join_expr(link: LinkSpec, alias: str) -> str:
    child_side = (
        f"CAST({qcol(link.child_table, link.child_column)} AS TEXT)"
        if link.child_cast == "text"
        else qcol(link.child_table, link.child_column)
    )
    parent_side = (
        f"CAST({qcol(alias, link.parent_column)} AS TEXT)"
        if link.parent_cast == "text"
        else qcol(alias, link.parent_column)
    )
    if link.parent_cast == "text":
        child_side = normalize_uuid_expr(child_side)
        parent_side = normalize_uuid_expr(parent_side)
    return f"{child_side} = {parent_side}"


def _orphan_alias(parent_table: str) -> str:
    return f"{parent_table}__orphan"


def _row_select_clause(table: TableSpec) -> str:
    columns = _row_columns(table)
    if columns is None:
        return f'SELECT "{table.name}".*'
    body = ",\n       ".join(qcol(table.name, column) for column in columns)
    return f"SELECT {body}"


def _row_columns(table: TableSpec) -> list[str] | None:
    """Return summary columns, or None for tables without ORM metadata.

    Binary (``LargeBinary``) and JSON-blob (``JsonType``) columns are excluded
    so ``rows`` sections stay compact and binary-safe.
    """
    from learning_platform.infrastructure.persistence.models import Base
    from learning_platform.infrastructure.persistence.models.base import JsonType

    metadata = Base.metadata.tables.get(table.name)
    if metadata is None:
        return None
    excluded = set(table.excluded_row_columns)
    return [
        column.name
        for column in metadata.columns
        if column.name not in excluded
        and not is_binary_column(column)
        and not isinstance(column.type, JsonType)
    ]


def _file_header(world: ReportWorld, block_name: str, table_name: str) -> str:
    table = world.tables[table_name]
    lines = [
        f"-- Table: {table_name}",
        f"-- Block: {block_name}",
        f"-- Generated SQL for the reporting DAG (GENERATOR_VERSION {GENERATOR_VERSION}).",
        "-- Sections are parsed by the loader and executed with bound key sets.",
    ]
    if table.links:
        lines.append("-- Links:")
        for link in table.links:
            lines.append(
                f"--   {link.relation_name} [{link.kind}]: "
                f"{link.child_table}.{link.child_column} = "
                f"{link.parent_table}.{link.parent_column}"
            )
    else:
        lines.append("-- Links: none (chain root)")
    return "\n".join(lines)


def _chain_roots(world: ReportWorld, table_names: list[str]) -> list[str]:
    return [
        name
        for name in table_names
        if world.tables[name].is_root or world.tables[name].primary_link is None
    ]


def _topo_tables(world: ReportWorld, table_names: list[str]) -> list[str]:
    depths: dict[str, int] = {}
    for name in table_names:
        depth = 0
        current = name
        while depth < 100:
            spec = world.tables[current]
            primary = spec.primary_link
            if primary is None or spec.is_root:
                break
            depth += 1
            current = primary.parent_table
        depths[name] = depth
    return sorted(table_names, key=lambda name: (depths[name], name))


def _require_pk_parent(world: ReportWorld, link: LinkSpec) -> None:
    parent = world.tables.get(link.parent_table)
    if parent is not None and link.parent_column != parent.pk:
        raise RegistryError(
            f"down-hop link '{link.relation_name}' references non-pk parent "
            f"column '{link.parent_column}'"
        )
