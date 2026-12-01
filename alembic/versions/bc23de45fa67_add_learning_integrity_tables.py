"""Add verified assessment, student assignment, and mastery policy tables.

Revision ID: bc23de45fa67
Revises: ab12cd34ef56
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "bc23de45fa67"
down_revision: str | None = "ab12cd34ef56"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "courses",
        sa.Column("provisioning_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("lp_practices", sa.Column("answer_key", JSONB(), nullable=True))
    op.add_column(
        "lp_practices",
        sa.Column("assessment_version", sa.String(), nullable=False, server_default="1"),
    )
    op.add_column("lp_quizzes", sa.Column("answer_key", JSONB(), nullable=True))
    op.add_column(
        "lp_quizzes",
        sa.Column("assessment_version", sa.String(), nullable=False, server_default="1"),
    )
    op.create_table(
        "student_plan_assignments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id"), nullable=False),
        sa.Column("study_plan_id", sa.Uuid(), nullable=False),
        sa.Column("study_plan_version", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="assigned"),
        sa.Column("target_date", sa.String(), nullable=True),
        sa.Column("pacing_minutes_per_week", sa.Integer(), nullable=True),
        sa.Column("assigned_at", sa.String(), nullable=False),
        sa.Column("completed_at", sa.String(), nullable=True),
        sa.UniqueConstraint("student_id", "course_id", name="uq_student_plan_course"),
    )
    op.create_table(
        "assessment_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("assessment_id", sa.Uuid(), nullable=False),
        sa.Column("assessment_type", sa.String(), nullable=False),
        sa.Column("assessment_version", sa.String(), nullable=False),
        sa.Column("answers", JSONB(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("verified_at", sa.String(), nullable=False),
    )
    op.create_index("idx_assessment_attempts_student", "assessment_attempts", ["student_id"])
    op.create_table(
        "mastery_policies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.String(), unique=True, nullable=False),
        sa.Column("practice_threshold_pct", sa.Float(), nullable=False, server_default="70"),
        sa.Column("quiz_threshold_pct", sa.Float(), nullable=False, server_default="70"),
        sa.Column(
            "lesson_requires_verified_evidence",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_table("mastery_policies")
    op.drop_index("idx_assessment_attempts_student", table_name="assessment_attempts")
    op.drop_table("assessment_attempts")
    op.drop_table("student_plan_assignments")
    op.drop_column("lp_quizzes", "assessment_version")
    op.drop_column("lp_quizzes", "answer_key")
    op.drop_column("lp_practices", "assessment_version")
    op.drop_column("lp_practices", "answer_key")
    op.drop_column("courses", "provisioning_attempts")
