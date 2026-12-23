"""Domain contract for persistent knowledge repositories."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from nexusai.domain.entities.document import Document
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.domain.interfaces.vector_store import VectorStore


@dataclass(frozen=True, slots=True)
class StoredDocument:
    """Persistent document metadata and indexed chunk count."""

    document: Document
    chunk_count: int


class KnowledgeRepository(Protocol):
    """Contract for persistent document intelligence storage."""

    def find_document(
        self,
        fingerprint: str,
    ) -> StoredDocument | None: ...

    def get_document(
        self,
        document_id: UUID,
    ) -> StoredDocument: ...

    def save_document(
        self,
        document: Document,
        chunks: tuple[EmbeddedChunk, ...],
    ) -> None: ...

    def list_documents(self) -> tuple[StoredDocument, ...]: ...

    def rebuild_index(self) -> VectorStore: ...
