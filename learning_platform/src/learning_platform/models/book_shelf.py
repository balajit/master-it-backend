from collections import defaultdict
from learning_platform.models.document import CanonicalDocument

from uuid import UUID, uuid4
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

# Assuming your existing CanonicalDocument model imports
# from canonical_document import CanonicalDocument

class Shelf(BaseModel):
    """
    Logical container that groups related CanonicalDocuments (e.g., from a web crawl,
    multi-chapter upload, or section collection) under a Course.
    """
    id: UUID = Field(default_factory=uuid4)
    course_id: UUID
    title: str
    description: str = ""
    is_implicit: bool = False  # True when auto-created for a single legacy document
    canonical_doc_ids: List[UUID] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DocumentEnvelope(BaseModel):
    """
    The output payload of the Document Processing Pipeline.
    Contains one or more CanonicalDocuments produced during ingestion.
    """
    envelope_id: UUID = Field(default_factory=uuid4)
    source_url_or_path: str
    documents: List[CanonicalDocument] = Field(default_factory=list)

