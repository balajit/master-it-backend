"""Explicit authorization policies for learner and instructor operations."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from database import get_course, get_enrollment, get_section, get_unit


def require_instructor_or_admin(user: dict[str, Any]) -> None:
    roles = {str(role).lower() for role in user.get("roles", [])}
    permissions = {str(permission).lower() for permission in user.get("permissions", [])}
    if not roles.intersection({"instructor", "admin"}) and not permissions.intersection(
        {"course:write", "course:manage", "section:unlock"}
    ):
        raise HTTPException(status_code=403, detail="Instructor or admin permission required")


async def require_course_manager(
    course_id: int, user: dict[str, Any], course: dict[str, Any] | None = None
) -> dict[str, Any]:
    require_instructor_or_admin(user)
    course = course or await get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    roles = {str(role).lower() for role in user.get("roles", [])}
    if "admin" not in roles and course["owner_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Course management permission required")
    return course


async def require_enrollment(course_id: int, user_id: int) -> None:
    enrollment = await get_enrollment(user_id, course_id)
    if not enrollment or enrollment.get("status") != "active":
        raise HTTPException(status_code=403, detail="Active course enrollment required")


async def require_course_access(
    course_id: int, user: dict[str, Any], course: dict[str, Any] | None = None
) -> None:
    """Allow enrolled learners and course managers to consume course content."""
    course = course or await get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    roles = {str(role).lower() for role in user.get("roles", [])}
    if "admin" in roles or course["owner_id"] == user["id"]:
        return
    await require_enrollment(course_id, int(user["id"]))


async def course_id_for_section(section_id: int) -> int:
    section = await get_section(section_id)
    if not section:
        raise HTTPException(status_code=404, detail="Section not found")
    unit = await get_unit(section["unit_id"])
    if not unit:
        raise HTTPException(status_code=404, detail="Unit not found")
    return int(unit["course_id"])


def require_self_or_admin(target_user_id: int, user: dict[str, Any]) -> None:
    roles = {str(role).lower() for role in user.get("roles", [])}
    if target_user_id != int(user["id"]) and "admin" not in roles:
        raise HTTPException(status_code=403, detail="Cannot modify another student's progress")
