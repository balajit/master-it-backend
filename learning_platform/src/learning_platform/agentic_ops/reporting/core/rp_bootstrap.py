"""Startup bootstrap: generate + verify the SQL tree (fail fast)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import text

from learning_platform.agentic_ops.reporting.core.rp_sql_builder import (
    GENERATOR_VERSION,
    expected_binds,
    expected_sections,
    generate_all,
    generate_table_sql,
    parse_sections,
    table_file_path,
)
from learning_platform.agentic_ops.reporting.rp_models import ReportWorld


class BootstrapError(RuntimeError):
    """Raised when generated SQL fails verification."""


def world_fingerprint(world: ReportWorld) -> str:
    """Deterministic fingerprint of the world + generator semantics.

    Written to the ``_generated.txt`` marker so the SQL tree is regenerated
    whenever the registry or the generator changes — stale files from an older
    build must never silently serve broken SQL.
    """
    payload = f"{GENERATOR_VERSION}:{world.model_dump_json()}".encode()
    return hashlib.sha256(payload).hexdigest()


def ensure_blocks(world: ReportWorld, sql_root: Path) -> list[Path]:
    """Generate the full SQL tree and verify every file.  Raises on failure."""
    written = generate_all(world, sql_root)
    verify_blocks(world, sql_root)
    return written


def verify_blocks(world: ReportWorld, sql_root: Path) -> None:
    """Verify every generated file matches the registry and compiles."""
    for block_name, block in world.blocks.items():
        for table_name in block.table_names:
            path = table_file_path(
                world=world,
                block_name=block_name,
                table_name=table_name,
                sql_root=sql_root,
            )
            if not path.exists():
                raise BootstrapError(f"missing generated file: {path}")

            expected = generate_table_sql(
                world=world,
                block_name=block_name,
                table_name=table_name,
            )
            written = path.read_text(encoding="utf-8")
            if written != expected:
                raise BootstrapError(f"generated file out of sync with registry: {path}")

            sections = parse_sections(written)
            expected_names = expected_sections(
                world=world,
                block_name=block_name,
                table_name=table_name,
            )
            if set(sections) != expected_names:
                raise BootstrapError(
                    f"section mismatch in {path}: "
                    f"found {sorted(sections)}, expected {sorted(expected_names)}"
                )

            for section_name, sql in sections.items():
                compiled = text(sql).compile()
                actual = {f":{name}" for name in compiled.params}
                declared = expected_binds(
                    world=world,
                    block_name=block_name,
                    table_name=table_name,
                    section_name=section_name,
                )
                if actual != declared:
                    raise BootstrapError(
                        f"bind mismatch in {path} section '{section_name}': "
                        f"SQL references {sorted(actual)}, "
                        f"registry declares {sorted(declared)}"
                    )
