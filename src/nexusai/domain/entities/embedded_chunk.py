"""Document chunks associated with semantic vectors."""

from dataclasses import dataclass, field

from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.interfaces.embedding_model import EmbeddingVector


@dataclass(frozen=True, slots=True)
class EmbeddedChunk:
    """A source chunk associated with a semantic vector."""

    chunk: DocumentChunk
    model_key: str
    vector: EmbeddingVector = field(repr=False)
