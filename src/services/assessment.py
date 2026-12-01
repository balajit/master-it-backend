"""Trusted assessment evaluation and immutable evidence creation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from database.base import engine
from database.models import AssessmentAttemptModel


def evaluate_answers(answers: list[int], answer_key: list[int]) -> float:
    if not answer_key or len(answers) != len(answer_key):
        raise ValueError("Answer count does not match the assessment version")
    if any(not isinstance(answer, int) or answer < 0 for answer in answers):
        raise ValueError("Answers must be non-negative integer choices")
    correct = sum(answer == expected for answer, expected in zip(answers, answer_key, strict=True))
    return round(correct / len(answer_key) * 100, 2)


async def record_verified_attempt(
    *,
    student_id: int,
    assessment_id: UUID,
    assessment_type: str,
    assessment_version: str,
    answers: list[int],
    score: float,
    passing_score: float,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    attempt = AssessmentAttemptModel(
        student_id=student_id,
        assessment_id=assessment_id,
        assessment_type=assessment_type,
        assessment_version=assessment_version,
        answers=answers,
        score=score,
        passed=score >= passing_score,
        verified_at=now,
    )
    async with AsyncSession(engine) as session:
        session.add(attempt)
        await session.commit()
        return {
            "attempt_id": attempt.id,
            "score": score,
            "passed": attempt.passed,
            "verified_at": now,
        }
