"""ORM model for canonical documents."""

from __future__ import annotations

import uuid
from datetime import datetime

import uuid

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from learning_platform.infrastructure.persistence.models.base import Base, JsonType


class CanonicalDocumentRow(Base):
    """A persisted canonical document (from the processing pipeline)."""

    __tablename__ = "lp_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(default="")
    source_type: Mapped[str | None] = mapped_column(String(16), nullable=True, default=None)
    title: Mapped[str] = mapped_column(default="")
    owner_sub: Mapped[str | None] = mapped_column(nullable=True, index=True)
    metadata_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="metadata", nullable=True
    )
    nodes_json: Mapped[dict[str, object] | None] = mapped_column(
        JsonType, name="nodes", nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Wave 5 — denormalized health (additive, nullable, no FK — denorm cache only)
    last_pipeline_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_pipeline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_process_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    downstream_counts: Mapped[dict[str, object] | None] = mapped_column(JsonType, nullable=True)
