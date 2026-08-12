"""Typed models for the data-driven reporting registry.

These models describe the tables participating in study-plan creation, how
each table links to its parent(s) in the FK graph, and the scope anchors used
to seed scoped walks.  ``rp_sql_builder`` turns them into per-table SQL
files; ``rp_walker`` walks the graph and executes the sections.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ScopeKind = Literal["global", "course", "document"]

LinkKind = Literal["fk", "value", "path"]


class LinkSpec(BaseModel):
    """A relation from this table to a parent table.

    ``kind``:
      - ``fk``    real DB foreign key
      - ``value`` logical FK (no DB constraint) or type-mismatched reference
      - ``path``  plain string equality (e.g. ``lp_documents.source =
        lp_document_process.abs_path``)

    ``child_cast`` / ``parent_cast`` express the ``CAST(... AS TEXT)`` needed
    when the two columns have different types (int vs uuid, uuid vs varchar).
    """

    kind: LinkKind
    child_table: str
    parent_table: str
    child_column: str
    parent_column: str = "id"
    child_cast: Literal["text"] | None = None
    parent_cast: Literal["text"] | None = None
    relation_name: str


class ExpectedNonEmpty(BaseModel):
    """A missing-table rule for one scope kind."""

    severity: Literal["info", "warning", "error"]
    reason: str
    related_tables: list[str] = Field(default_factory=list)


class TableSpec(BaseModel):
    """Declarative description of one reported table."""

    name: str
    pk: str = "id"
    links: list[LinkSpec] = Field(default_factory=list)
    required_columns: list[str] = Field(default_factory=list)
    expected_non_empty: dict[ScopeKind, ExpectedNonEmpty] = Field(default_factory=dict)
    excluded_row_columns: list[str] = Field(default_factory=list)
    block: str = ""
    order: int = 0
    is_root: bool = False
    is_junction: bool = False

    @property
    def primary_link(self) -> LinkSpec | None:
        return self.links[0] if self.links else None

    @property
    def parent(self) -> str | None:
        link = self.primary_link
        return link.parent_table if link is not None else None


class ScopeAnchor(BaseModel):
    """Scope anchor for one block + scope kind.

    ``table`` is ``None`` when the predicate does not reference any table
    (i.e. ``1=1`` / ``1=0`` shortcuts).
    """

    table: str | None
    predicate: str
    params: list[str] = Field(default_factory=list)


class BlockSpec(BaseModel):
    """A named grouping of tables plus per-scope anchors."""

    name: str
    table_names: list[str]
    anchors: dict[ScopeKind, ScopeAnchor]


class ReportWorld(BaseModel):
    """The global registry: all tables + blocks."""

    tables: dict[str, TableSpec]
    blocks: dict[str, BlockSpec]


class DependencyNode(BaseModel):
    """One node in a dependency-chain diagnostic."""

    table_name: str
    row_count: int
    status: Literal["ok", "empty"]
    reason: str = ""


class DependencyChainReport(BaseModel):
    """Result of walking the dependency graph for one target table."""

    target_table: str
    scope_kind: ScopeKind
    chain: list[DependencyNode] = Field(default_factory=list)
    broken: list[str] = Field(default_factory=list)


def qcol(table: str, column: str) -> str:
    """Quote a ``table.column`` reference for SQL portability."""
    return f'"{table}"."{column}"'


def cast_expr(table: str, column: str, cast: Literal["text"] | None) -> str:
    if cast == "text":
        return f"CAST({qcol(table, column)} AS TEXT)"
    return qcol(table, column)


def normalize_uuid_expr(expr: str) -> str:
    """Wrap an expression so UUID dashes are ignored.

    SQLite stores ``uuid.UUID`` columns as dash-less hex while VARCHAR
    ``document_id``/``lesson_id`` copies keep the dashed ``str(uuid)`` form;
    PostgreSQL ``CAST(uuid AS TEXT)`` is dashed again.  Normalising both sides
    makes the same generated SQL match on either engine.
    """
    return f"REPLACE({expr}, '-', '')"


def fk_link(
    relation_name: str,
    child_table: str,
    parent_table: str,
    child_column: str,
    parent_column: str = "id",
) -> LinkSpec:
    """Factory for a real DB foreign key relation."""
    return LinkSpec(
        kind="fk",
        child_table=child_table,
        parent_table=parent_table,
        child_column=child_column,
        parent_column=parent_column,
        relation_name=relation_name,
    )


def value_link(
    relation_name: str,
    child_table: str,
    parent_table: str,
    child_column: str,
    parent_column: str = "id",
    *,
    child_cast: Literal["text"] | None = None,
    parent_cast: Literal["text"] | None = None,
) -> LinkSpec:
    """Factory for a logical FK (no DB constraint, possibly type-mismatched)."""
    return LinkSpec(
        kind="value",
        child_table=child_table,
        parent_table=parent_table,
        child_column=child_column,
        parent_column=parent_column,
        child_cast=child_cast,
        parent_cast=parent_cast,
        relation_name=relation_name,
    )


def path_link(
    relation_name: str,
    child_table: str,
    parent_table: str,
    child_column: str,
    parent_column: str,
) -> LinkSpec:
    """Factory for a plain string-equality relation (e.g. source=abs_path)."""
    return LinkSpec(
        kind="path",
        child_table=child_table,
        parent_table=parent_table,
        child_column=child_column,
        parent_column=parent_column,
        relation_name=relation_name,
    )


def join_expr(link: LinkSpec) -> str:
    """SQL equality expression for a link, honouring column casts.

    Value links cast to text compare UUID identifiers; those sides are
    dash-normalised (see ``normalize_uuid_expr``) so hex vs dashed forms of the
    same UUID still match.
    """
    left = cast_expr(link.child_table, link.child_column, link.child_cast)
    right = cast_expr(link.parent_table, link.parent_column, link.parent_cast)
    if link.parent_cast == "text":
        left = normalize_uuid_expr(left)
        right = normalize_uuid_expr(right)
    return f"{left} = {right}"


def param_names(predicate: str) -> list[str]:
    """Return the ``:name`` bind parameter names referenced in a predicate."""
    names: list[str] = []
    for token in predicate.replace(":", " :").split():
        if token.startswith(":") and len(token) > 1:
            name = token[1:].rstrip("),. ")
            if name and name not in names:
                names.append(name)
    return names


def predicate_is_trivial(predicate: str) -> bool:
    return predicate.strip() in {"1=1", "1=0"}


def is_binary_column(column: Any) -> bool:
    """Return True when a SQLAlchemy column stores raw binary data."""
    try:
        from sqlalchemy import LargeBinary

        return isinstance(column.type, LargeBinary)
    except ImportError:  # pragma: no cover - sqlalchemy is always present
        return False
