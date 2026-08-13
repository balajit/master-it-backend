from __future__ import annotations

from datetime import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from learning_platform.infrastructure.persistence.models.base import Base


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
