"""Schema drift detection between SQLAlchemy model metadata and a live database.

Used by ``scripts/check_migrations.py --check-schema`` and the integration
schema-sync test.  Detects missing/extra tables, column drift, and index drift
(including partial unique indexes such as ``uq_user_flashcards_request_active``)
so that schema changes stay the exclusive domain of Alembic migrations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Set, Tuple, TypeAlias

from sqlalchemy import Index as SaIndex
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine

ColumnMap: TypeAlias = Dict[str, Set[str]]
IndexSig: TypeAlias = Tuple[str, bool, bool]  # (name, is_unique, has_predicate)
IndexMap: TypeAlias = Dict[str, Set[IndexSig]]

DEFAULT_DATABASE_URL: str = (
    "postgresql+asyncpg://postgres_user:secure_password_here"
    "@localhost:5433/learning_platform_testing"
)


def _model_has_predicate(index: SaIndex) -> bool:
    """Return True when a model index declares a ``postgresql_where`` clause."""
    try:
        where = index.dialect_options["postgresql"].get("where")
    except KeyError:
        where = None
    return where is not None


def _db_has_predicate(indexdef: str) -> bool:
    """Return True when ``pg_get_indexdef`` output contains a WHERE clause.

    Only presence is compared, not exact text: PostgreSQL canonicalises
    predicates (e.g. ``status IN ('pending', 'in_progress')`` becomes
    ``((status)::text = ANY ((ARRAY[...])::text[]))``), so comparing exact text
    would produce false positives.  Presence is enough to catch a partial index
    silently becoming a full index (or vice versa).
    """
    return " WHERE " in indexdef


def columns_from_metadata(metadata: MetaData) -> ColumnMap:
    """Map of table name -> set of column names from model metadata."""
    return {
        table_name: set(table.columns.keys())
        for table_name, table in metadata.tables.items()
    }


def indexes_from_metadata(metadata: MetaData) -> IndexMap:
    """Map of table name -> set of index signatures from model metadata.

    Only explicit ``Index`` objects are included; constraint-backed indexes
    (primary keys, unique constraints) are represented on the database side by
    ``pg_constraint`` and are excluded from both comparisons.
    """
    result: IndexMap = {}
    for table_name, table in metadata.tables.items():
        signatures: Set[IndexSig] = {
            (index.name, bool(index.unique), _model_has_predicate(index))
            for index in table.indexes
        }
        if signatures:
            result[table_name] = signatures
    return result


def merged_metadata() -> MetaData:
    """Merge core and learning-platform metadata (mirrors ``alembic/env.py``).

    Builds a fresh ``MetaData`` so the application's ``Base.metadata`` is not
    mutated as a side effect of running a schema check.
    """
    from database.base import Base
    from learning_platform.infrastructure.persistence.models import Base as LpBase

    merged = MetaData()
    for table_name, table in Base.metadata.tables.items():
        merged._add_table(table_name, table.schema, table)
    for table_name, table in LpBase.metadata.tables.items():
        if table_name not in merged.tables:
            merged._add_table(table_name, table.schema, table)
    return merged


async def columns_from_db(engine: AsyncEngine) -> ColumnMap:
    """Map of table name -> set of column names in the live database."""
    columns: ColumnMap = {}
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "AND table_name <> 'alembic_version' "
                "ORDER BY table_name, ordinal_position"
            )
        )
        for table_name, column_name in result:
            columns.setdefault(table_name, set()).add(column_name)
    return columns


async def indexes_from_db(engine: AsyncEngine) -> IndexMap:
    """Map of table name -> set of index signatures in the live database.

    Constraint-backed indexes are excluded so only explicit indexes (the ones
    declared on models) are compared.
    """
    indexes: IndexMap = {}
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                """
                SELECT t.relname AS table_name,
                       i.relname AS index_name,
                       ix.indisunique AS is_unique,
                       pg_get_indexdef(ix.indexrelid) AS indexdef
                FROM pg_index ix
                JOIN pg_class i ON i.oid = ix.indexrelid
                JOIN pg_class t ON t.oid = ix.indrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = 'public'
                  AND t.relname <> 'alembic_version'
                  AND NOT EXISTS (
                      SELECT 1 FROM pg_constraint c WHERE c.conindid = ix.indexrelid
                  )
                """
            )
        )
        for table_name, index_name, is_unique, indexdef in result:
            signature: IndexSig = (
                index_name,
                bool(is_unique),
                _db_has_predicate(indexdef),
            )
            indexes.setdefault(table_name, set()).add(signature)
    return indexes


@dataclass
class SchemaReport:
    """Result of comparing model metadata against a live database schema."""

    missing_tables: list[str] = field(default_factory=list)
    extra_tables: list[str] = field(default_factory=list)
    missing_columns: dict[str, list[str]] = field(default_factory=dict)
    extra_columns: dict[str, list[str]] = field(default_factory=dict)
    missing_indexes: dict[str, list[IndexSig]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """True when the schemas match with no drift of any kind."""
        return not (
            self.missing_tables
            or self.extra_tables
            or self.missing_columns
            or self.extra_columns
            or self.missing_indexes
        )

    def summary(self) -> str:
        """Human-readable summary of all drift, or OK when in sync."""
        if self.ok:
            return "schema OK: metadata and database are in sync"
        lines: list[str] = []
        if self.missing_tables:
            lines.append(f"missing tables: {', '.join(sorted(self.missing_tables))}")
        if self.extra_tables:
            lines.append(f"extra tables: {', '.join(sorted(self.extra_tables))}")
        for table in sorted(self.missing_columns):
            lines.append(
                f"missing columns in {table}: "
                f"{', '.join(sorted(self.missing_columns[table]))}"
            )
        for table in sorted(self.extra_columns):
            lines.append(
                f"extra columns in {table}: "
                f"{', '.join(sorted(self.extra_columns[table]))}"
            )
        for table in sorted(self.missing_indexes):
            lines.append(
                f"missing indexes in {table}: "
                f"{', '.join(repr(s) for s in sorted(self.missing_indexes[table]))}"
            )
        return "\n".join(lines)


def compare_schemas(
    model_columns: ColumnMap,
    db_columns: ColumnMap,
    model_indexes: IndexMap,
    db_indexes: IndexMap,
) -> SchemaReport:
    """Compare model metadata against live database schema, reporting drift.

    Tables and columns are compared in both directions.  Indexes are compared
    in the model -> database direction only: indexes the models require must
    exist in the database with the same uniqueness and predicate presence, but
    extra indexes in the database (e.g. created by migrations but not declared
    on models) are tolerated and do not fail the check.
    """
    model_tables: Set[str] = set(model_columns)
    db_tables: Set[str] = set(db_columns)

    report = SchemaReport(
        missing_tables=sorted(model_tables - db_tables),
        extra_tables=sorted(db_tables - model_tables),
    )

    for table in sorted(model_tables & db_tables):
        model_cols = model_columns[table]
        db_cols = db_columns[table]
        if model_cols != db_cols:
            report.missing_columns[table] = sorted(model_cols - db_cols)
            report.extra_columns[table] = sorted(db_cols - model_cols)

        model_ix = model_indexes.get(table, set())
        db_ix = db_indexes.get(table, set())
        missing = sorted(model_ix - db_ix)
        if missing:
            report.missing_indexes[table] = missing

    return report
