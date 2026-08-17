"""Typed resume state for ``lp_document_process.resume_state``.

Provides ``ResumeStateV1`` envelope with lazy migration from legacy flat blobs.
No DDL — reads tolerate any JSON, writes persist the envelope.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from learning_platform.infrastructure.persistence.models.document_process import DocumentProcessRow


class ResumeCheckpoint(BaseModel):
    normalized_document: dict[str, object] | None = None
    units: list[dict[str, object]] = Field(default_factory=list)
    concepts: dict[str, object] | None = None
    graph: dict[str, object] | None = None
    artifacts: dict[str, object] = Field(default_factory=dict)


class ResumeStateV1(BaseModel):
    schema_version: Literal[1] = 1
    last_completed_stage: str | None = None
    failed_stage: str | None = None
    checkpoint: ResumeCheckpoint = Field(default_factory=ResumeCheckpoint)
    metrics: dict[str, object] = Field(default_factory=dict)

    @classmethod
    def from_legacy(
        cls, raw: dict[str, object] | None, row: DocumentProcessRow | None = None
    ) -> ResumeStateV1 | None:
        """Normalize a legacy or enveloped blob into ``ResumeStateV1``.

        Returns ``None`` when ``raw`` is ``None``/empty.
        Handles:
        - ``None`` → ``None``
        - already-enveloped ``{"schema_version":1, ...}`` → validated as-is
        - flat legacy ``{"normalized_document": {...}, "units": [...]}`` → wrapped
        """
        if raw is None:
            return None
        if not isinstance(raw, dict):
            return None
        if not raw:
            return None
        # Already enveloped
        if raw.get("schema_version") == 1 and "checkpoint" in raw:
            try:
                return cls.model_validate(raw)
            except Exception:
                # Fall through to legacy handling
                pass
        # Legacy flat shape — hoist known keys into checkpoint
        checkpoint_keys = {
            "normalized_document",
            "units",
            "concepts",
            "graph",
            "artifacts",
        }
        checkpoint_data: dict[str, object] = {}
        leftover_metrics: dict[str, object] = {}
        for k, v in raw.items():
            if k in checkpoint_keys:
                checkpoint_data[k] = v  # type: ignore[assignment]
            elif k in ("last_completed_stage", "failed_stage", "schema_version"):
                # handled separately
                continue
            else:
                leftover_metrics[k] = v
        # Prefer row's stage columns when legacy blob lacks them
        last_completed = raw.get("last_completed_stage")
        failed = raw.get("failed_stage")
        if row is not None:
            if last_completed is None:
                last_completed = getattr(row, "last_completed_stage", None)
            if failed is None:
                failed = getattr(row, "failed_stage", None)
        try:
            checkpoint = ResumeCheckpoint.model_validate(checkpoint_data)
        except Exception:
            checkpoint = ResumeCheckpoint()
            # Best-effort: keep raw checkpoint_data as-is for debugging
            if isinstance(checkpoint_data.get("units"), list):
                checkpoint.units = checkpoint_data["units"]  # type: ignore[assignment]
        return cls(
            last_completed_stage=last_completed if isinstance(last_completed, str) else None,
            failed_stage=failed if isinstance(failed, str) else None,
            checkpoint=checkpoint,
            metrics=leftover_metrics,
        )

    def is_complete_for(self, stage: str) -> bool:
        """Return True if the checkpoint contains data for ``stage``."""
        stage_to_field: dict[str, str] = {
            "normalizer": "normalized_document",
            "parser": "normalized_document",
            "book_assembler": "normalized_document",
            "learning_unit_builder": "units",
            "concept_extractor": "concepts",
            "graph_builder": "graph",
            "sequence_builder": "graph",
        }
        field = stage_to_field.get(stage)
        if field is None:
            return False
        val = getattr(self.checkpoint, field, None)
        if val is None:
            return False
        if isinstance(val, list):
            return len(val) > 0
        if isinstance(val, dict):
            return len(val) > 0
        return True
