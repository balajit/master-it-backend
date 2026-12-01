"""Persistence for learner-specific assignments to LP StudyPlan versions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.base import engine
from database.models import StudentPlanAssignmentModel


async def assign_student_plan(
    *, student_id: int, course_id: int, study_plan_id: UUID, version: str = "1"
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    async with AsyncSession(engine) as session:
        existing = (
            await session.execute(
                select(StudentPlanAssignmentModel).where(
                    StudentPlanAssignmentModel.student_id == student_id,
                    StudentPlanAssignmentModel.course_id == course_id,
                )
            )
        ).scalar_one_or_none()
        if existing:
            return _to_dict(existing)
        assignment = StudentPlanAssignmentModel(
            student_id=student_id,
            course_id=course_id,
            study_plan_id=study_plan_id,
            study_plan_version=version,
            assigned_at=now,
        )
        session.add(assignment)
        await session.commit()
        await session.refresh(assignment)
        return _to_dict(assignment)


def _to_dict(row: StudentPlanAssignmentModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "course_id": row.course_id,
        "study_plan_id": row.study_plan_id,
        "study_plan_version": row.study_plan_version,
        "status": row.status,
        "assigned_at": row.assigned_at,
    }
