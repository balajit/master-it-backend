"""Pipeline error taxonomy for triaging agent.

Single source of truth for error_code values used in CHECK constraints
on ``lp_document_process`` and ``lp_pipeline_logs``.
"""

from __future__ import annotations

import asyncio
from enum import Enum


class PipelineErrorCode(str, Enum):
    PARSER_TIMEOUT = "PARSER_TIMEOUT"
    PARSER_OOM = "PARSER_OOM"
    PARSER_MALFORMED_PDF = "PARSER_MALFORMED_PDF"
    NORMALIZER_SCHEMA_VIOLATION = "NORMALIZER_SCHEMA_VIOLATION"
    ENRICHER_LLM_QUOTA = "ENRICHER_LLM_QUOTA"
    ENRICHER_LLM_TIMEOUT = "ENRICHER_LLM_TIMEOUT"
    ENRICHER_INVALID_JSON = "ENRICHER_INVALID_JSON"
    CONCEPT_DUPLICATE = "CONCEPT_DUPLICATE"
    CONCEPT_ORPHAN = "CONCEPT_ORPHAN"
    GRAPH_CYCLE = "GRAPH_CYCLE"
    GRAPH_DISCONNECTED = "GRAPH_DISCONNECTED"
    SEQUENCE_MISSING_PREREQ = "SEQUENCE_MISSING_PREREQ"
    BOOK_RENDER_FAILED = "BOOK_RENDER_FAILED"
    IO_NOT_FOUND = "IO_NOT_FOUND"
    IO_PERMISSION = "IO_PERMISSION"
    IO_CORRUPT = "IO_CORRUPT"
    UNKNOWN = "UNKNOWN"


# Mapping of exception substrings / types to error codes.
# Order matters — first match wins.
_SUBSTRING_MAP: list[tuple[str, PipelineErrorCode]] = [
    ("quota", PipelineErrorCode.ENRICHER_LLM_QUOTA),
    ("rate limit", PipelineErrorCode.ENRICHER_LLM_QUOTA),
    ("429", PipelineErrorCode.ENRICHER_LLM_QUOTA),
    ("timeout", PipelineErrorCode.PARSER_TIMEOUT),
    ("timed out", PipelineErrorCode.PARSER_TIMEOUT),
    ("oom", PipelineErrorCode.PARSER_OOM),
    ("out of memory", PipelineErrorCode.PARSER_OOM),
    ("malformed", PipelineErrorCode.PARSER_MALFORMED_PDF),
    ("schema violation", PipelineErrorCode.NORMALIZER_SCHEMA_VIOLATION),
    ("invalid json", PipelineErrorCode.ENRICHER_INVALID_JSON),
    ("json", PipelineErrorCode.ENRICHER_INVALID_JSON),
    ("cycle", PipelineErrorCode.GRAPH_CYCLE),
    ("disconnected", PipelineErrorCode.GRAPH_DISCONNECTED),
    ("missing prereq", PipelineErrorCode.SEQUENCE_MISSING_PREREQ),
    ("not found", PipelineErrorCode.IO_NOT_FOUND),
    ("no such file", PipelineErrorCode.IO_NOT_FOUND),
    ("permission", PipelineErrorCode.IO_PERMISSION),
    ("corrupt", PipelineErrorCode.IO_CORRUPT),
]


def classify_error(exc: BaseException | str | None) -> PipelineErrorCode:
    """Classify an exception or message into a typed error code.

    Falls back to ``UNKNOWN`` when no pattern matches.
    """
    if exc is None:
        return PipelineErrorCode.UNKNOWN
    # Handle asyncio.TimeoutError specially — it often has no message
    if isinstance(exc, asyncio.TimeoutError):
        return PipelineErrorCode.PARSER_TIMEOUT
    text = str(exc).lower() if not isinstance(exc, str) else exc.lower()
    if not text.strip():
        if isinstance(exc, TimeoutError):
            return PipelineErrorCode.PARSER_TIMEOUT
        if isinstance(exc, MemoryError):
            return PipelineErrorCode.PARSER_OOM
        if isinstance(exc, FileNotFoundError):
            return PipelineErrorCode.IO_NOT_FOUND
        if isinstance(exc, PermissionError):
            return PipelineErrorCode.IO_PERMISSION
        return PipelineErrorCode.UNKNOWN
    # Type-based fast paths
    if isinstance(exc, FileNotFoundError):
        return PipelineErrorCode.IO_NOT_FOUND
    if isinstance(exc, PermissionError):
        return PipelineErrorCode.IO_PERMISSION
    if isinstance(exc, MemoryError):
        return PipelineErrorCode.PARSER_OOM
    if isinstance(exc, TimeoutError):
        return PipelineErrorCode.PARSER_TIMEOUT
    for substr, code in _SUBSTRING_MAP:
        if substr in text:
            return code
    return PipelineErrorCode.UNKNOWN
