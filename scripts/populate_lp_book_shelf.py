#!/usr/bin/env python3
"""Populate lp_book_shelf rows from the courses table.

For every course a ``lp_book_shelf`` row is created with:
- ``name``      ← courses.title
- ``course_id`` ← deterministic UUID derived from courses.id (integer),
                  matching the int→uuid mapping used by the
                  ``f7e8d9c0b1a2`` migration
                  (``00000000-0000-0000-0000-`` + zero-padded 12-digit id).

The script is idempotent: existing shelves are matched by ``course_id`` and
skipped, so re-running never creates duplicates.

Usage:
    uv run python scripts/populate_lp_book_shelf.py --env testing
    uv run python scripts/populate_lp_book_shelf.py --env production
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from dotenv import dotenv_values
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

ROOT: Path = Path(__file__).resolve().parent.parent
SRC: Path = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from database import CourseModel  # noqa: E402
from database.repositories.courses import course_id_to_uuid  # noqa: E402
from learning_platform.infrastructure.persistence.models import BookShelfRow  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Populate lp_book_shelf rows from the courses table"
    )
    parser.add_argument(
        "--env",
        choices=["testing", "production"],
        required=True,
        help="Target database environment",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be inserted without writing to the database",
    )
    return parser.parse_args()


def _load_database_url(env_name: str) -> str:
    env_file: Path = ROOT / f".env.{env_name}"
    if not env_file.exists():
        raise FileNotFoundError(f"Missing env file: {env_file}")

    env_values: dict[str, str | None] = dotenv_values(env_file)
    raw_url: str | None = env_values.get("DATABASE_URL")
    database_url: str = str(raw_url).strip() if raw_url is not None else ""
    if not database_url:
        raise ValueError(f"DATABASE_URL is missing in {env_file.name}")
    return database_url


async def _populate_shelves(database_url: str, env_name: str, dry_run: bool) -> None:
    engine = create_async_engine(database_url, echo=False)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with session_factory() as session:
            courses = (
                await session.execute(select(CourseModel.id, CourseModel.title))
            ).all()

            existing_course_ids: set[UUID] = set(
                (await session.execute(select(BookShelfRow.course_id))).scalars().all()
            )

            now: datetime = datetime.now(timezone.utc)
            created: int = 0
            skipped: int = 0

            for course_id, title in courses:
                shelf_course_id: UUID = course_id_to_uuid(course_id)
                if shelf_course_id in existing_course_ids:
                    print(
                        f"[skip] shelf already exists for course_id={course_id} "
                        f"(title={title!r})"
                    )
                    skipped += 1
                    continue

                print(
                    f"[{'dry-run' if dry_run else 'insert'}] "
                    f"course_id={course_id} (title={title!r}) "
                    f"→ lp_book_shelf course_id={shelf_course_id}"
                )
                if not dry_run:
                    session.add(
                        BookShelfRow(
                            name=title,
                            course_id=shelf_course_id,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                created += 1

            if not dry_run:
                await session.commit()

        print(f"\n[ok] lp_book_shelf populate complete ({env_name} DB)")
        print(f"     courses processed: {len(courses)}")
        print(f"     shelves created: {created}")
        print(f"     shelves skipped: {skipped}")
    finally:
        await engine.dispose()


async def main() -> None:
    args = _parse_args()
    database_url: str = _load_database_url(args.env)
    print(f"[info] Using DATABASE_URL from .env.{args.env}")
    await _populate_shelves(database_url, args.env, args.dry_run)


if __name__ == "__main__":
    asyncio.run(main())
