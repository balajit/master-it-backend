from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from learning_platform.infrastructure.persistence.models.base import Base, JsonType


class PipelineLogRow(Base):
    __tablename__ = "lp_pipeline_logs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(String(512), default="")
    stage: Mapped[str] = mapped_column(String(128), default="")
    output: Mapped[str] = mapped_column(String(1024), default="")
    result: Mapped[str] = mapped_column(String(16), default="success")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    document_process_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lp_document_process.id"), nullable=True, index=True
    )

    # Wave 1 — leaf telemetry (additive, nullable for compat)
    source_full: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    stage_output_json: Mapped[dict[str, object] | None] = mapped_column(JsonType, nullable=True)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Wave 2 — direct document correlation (nullable for legacy)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lp_documents.id", ondelete="SET NULL"), nullable=True
    )

    # Wave 3 — error taxonomy + timing window
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
