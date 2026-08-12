"""Shared machinery for the data-driven reporting system."""

from __future__ import annotations

from learning_platform.agentic_ops.reporting.core.rp_registry import (
    RegistryError,
    block_for_table,
    build_world,
    chain_for_table,
    validate_world,
)

__all__ = [
    "RegistryError",
    "block_for_table",
    "build_world",
    "chain_for_table",
    "validate_world",
]
