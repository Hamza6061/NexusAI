"""Domain contract for semantic vector storage."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.domain.interfaces.embedding_model import EmbeddingVector


@dataclass(frozen=True, slots=True)
class SearchHit:
    """A retrieved source chunk and its similarity score."""

    chunk: DocumentChunk
    score: float


class VectorStore(Protocol):
    """Contract implemented by vector search providers."""

    @property
    def model_key(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    @property
    def count(self) -> int: ...

    def add(
        self,
        chunks: tuple[EmbeddedChunk, ...],
    ) -> None: ...

    def search(
        self,
        query: EmbeddingVector,
        *,
        top_k: int = 5,
        document_id: UUID | None = None,
        page_number: int | None = None,
    ) -> tuple[SearchHit, ...]: ...
