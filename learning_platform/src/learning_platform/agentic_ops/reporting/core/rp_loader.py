"""Load generated per-table SQL files from disk, with caching.

Each table file is parsed once into its sections (``-- === <name> ===``
markup, see ``rp_sql_builder.parse_sections``) and cached by ``block/table``.
"""

from __future__ import annotations

from pathlib import Path

from learning_platform.agentic_ops.reporting.core.rp_sql_builder import parse_sections


class SqlLoadError(RuntimeError):
    """Raised when a generated section is missing or unreadable."""


class TableSql:
    """One parsed per-table SQL file: ``{section_name: sql}``."""

    def __init__(self, sections: dict[str, str]) -> None:
        self._sections = sections

    @property
    def names(self) -> set[str]:
        return set(self._sections)

    def section(self, name: str) -> str:
        try:
            return self._sections[name]
        except KeyError as exc:
            raise SqlLoadError(f"missing SQL section '{name}'") from exc


class SqlLoader:
    """Read and cache generated per-table SQL files."""

    def __init__(self, sql_root: Path) -> None:
        self._sql_root = sql_root
        self._cache: dict[str, TableSql] = {}

    @property
    def sql_root(self) -> Path:
        return self._sql_root

    def table(self, block: str, table: str) -> TableSql:
        """Return the parsed SQL file for one (block, table)."""
        key = f"{block}/{table}"
        if key not in self._cache:
            full_path = self._sql_root / block / f"{table}.sql"
            if not full_path.exists():
                raise SqlLoadError(f"missing generated SQL file: {full_path}")
            self._cache[key] = TableSql(parse_sections(full_path.read_text(encoding="utf-8")))
        return self._cache[key]
