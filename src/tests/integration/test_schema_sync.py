"""Integration tests: the migrated test DB schema must match model metadata.

The ``db_engine`` fixture rebuilds ``public`` from ``alembic upgrade head``, so
these tests validate that migrations and model metadata stay in sync
(including indexes, e.g. the partial unique index on
``lp_user_flashcards_request``).
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from database.schema_check import (
    columns_from_db,
    columns_from_metadata,
    compare_schemas,
    indexes_from_db,
    indexes_from_metadata,
    merged_metadata,
)


@pytest.mark.asyncio(loop_scope="session")
async def test_migrated_schema_matches_metadata(db_engine: AsyncEngine) -> None:
    metadata = merged_metadata()
    db_columns = await columns_from_db(db_engine)
    db_indexes = await indexes_from_db(db_engine)
    report = compare_schemas(
        columns_from_metadata(metadata),
        db_columns,
        indexes_from_metadata(metadata),
        db_indexes,
    )
    assert report.ok, report.summary()


@pytest.mark.asyncio(loop_scope="session")
async def test_partial_unique_index_exists_at_head(db_engine: AsyncEngine) -> None:
    """The dedup lock index must exist in migrations, not just in metadata."""
    db_indexes = await indexes_from_db(db_engine)
    signature = ("uq_user_flashcards_request_active", True, True)
    assert signature in db_indexes["lp_user_flashcards_request"]
