#!/usr/bin/env python3
"""Validate Alembic migration state for CI/local checks.

Checks performed:
1. Exactly one migration head exists.
2. (Optional, --check-current) The configured DB is at that head revision.
3. (Optional, --check-schema) The configured DB schema (tables, columns,
   indexes) matches the SQLAlchemy model metadata.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from database.schema_check import SchemaReport

ROOT: Path = Path(__file__).resolve().parent.parent


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )


def _parse_heads(output: str) -> list[str]:
    revs: list[str] = []
    for line in output.splitlines():
        m = re.match(r"^([0-9a-f]+)\s+\(head\)", line.strip())
        if m:
            revs.append(m.group(1))
    return revs


def _parse_current(output: str) -> str | None:
    for line in output.splitlines():
        m = re.search(r"\b([0-9a-f]{7,})\b", line)
        if m:
            return m.group(1)
    return None


def _schema_report() -> SchemaReport | None:
    """Introspect the live DB and compare it to the merged model metadata."""
    src_dir: str = str(ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)

    import asyncio

    from database.schema_check import (
        DEFAULT_DATABASE_URL,
        columns_from_db,
        columns_from_metadata,
        compare_schemas,
        indexes_from_db,
        indexes_from_metadata,
        merged_metadata,
    )
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    url: str = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)

    async def _run() -> SchemaReport:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            db_columns = await columns_from_db(engine)
            db_indexes = await indexes_from_db(engine)
        finally:
            await engine.dispose()
        metadata = merged_metadata()
        return compare_schemas(
            columns_from_metadata(metadata),
            db_columns,
            indexes_from_metadata(metadata),
            db_indexes,
        )

    try:
        return asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001
        print(f"[schema] Failed to introspect database at {url}: {exc}")
        return None


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate Alembic migration state")
    parser.add_argument(
        "--check-current",
        action="store_true",
        help="Also require current database revision to equal migration head",
    )
    parser.add_argument(
        "--check-schema",
        action="store_true",
        help="Also require the database schema to match the model metadata",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    heads_proc = _run(["uv", "run", "alembic", "heads"])
    if heads_proc.returncode != 0:
        print(heads_proc.stdout)
        print(heads_proc.stderr)
        print("[migrations] Failed to inspect alembic heads")
        return 1

    heads = _parse_heads(heads_proc.stdout)
    if len(heads) != 1:
        print(heads_proc.stdout)
        print(f"[migrations] Expected exactly 1 head, found {len(heads)}")
        return 1

    head = heads[0]

    if not (args.check_current or args.check_schema):
        print(f"[migrations] OK: single head {head}")
        return 0

    checks: list[str] = []

    if args.check_current:
        current_proc = _run(["uv", "run", "alembic", "current"])
        if current_proc.returncode != 0:
            print(current_proc.stdout)
            print(current_proc.stderr)
            print("[migrations] Failed to inspect current migration revision")
            return 1

        current = _parse_current(current_proc.stdout)
        if current is None:
            print(current_proc.stdout)
            print("[migrations] Could not parse current migration revision")
            return 1

        if current != head:
            print(f"[migrations] Database not at head: current={current}, head={head}")
            return 1
        checks.append("database at head")

    if args.check_schema:
        report = _schema_report()
        if report is None:
            return 1
        print(f"[schema] {report.summary()}")
        if not report.ok:
            return 1
        checks.append("schema in sync")

    print(f"[migrations] OK: single head {head}, {', '.join(checks)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
