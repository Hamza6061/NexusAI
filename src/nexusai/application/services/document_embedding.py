"""Document and query embedding orchestration."""

from dataclasses import dataclass, field
from math import hypot, isclose, isfinite
from time import perf_counter

from nexusai.core.exceptions import (
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.interfaces.embedding_model import (
    EmbeddingModel,
    EmbeddingVector,
)


@dataclass(frozen=True, slots=True)
class EmbeddedChunk:
    """A source chunk associated with a semantic vector."""

    chunk: DocumentChunk
    model_key: str
    vector: EmbeddingVector = field(repr=False)


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    """Document embeddings and inference statistics."""

    chunks: tuple[EmbeddedChunk, ...]
    model_key: str
    dimension: int
    elapsed_ms: float

    @property
    def vector_count(self) -> int:
        """Return the number of generated vectors."""

        return len(self.chunks)


@dataclass(frozen=True, slots=True)
class DocumentEmbeddingService:
    """Associate validated source chunks with semantic vectors."""

    model: EmbeddingModel

    def _encode(
        self,
        texts: tuple[str, ...],
    ) -> tuple[EmbeddingVector, ...]:
        """Validate the embedding provider output."""

        vectors = self.model.encode(texts)

        if not isinstance(vectors, tuple) or len(vectors) != len(texts):
            raise ModelUnavailableError(
                "Embedding provider returned an invalid vector count."
            )

        for vector in vectors:
            if not isinstance(vector, tuple) or len(vector) != self.model.dimension:
                raise ModelUnavailableError(
                    "Embedding provider returned invalid dimensions."
                )

            if any(
                not isinstance(value, float) or not isfinite(value) for value in vector
            ):
                raise ModelUnavailableError(
                    "Embedding provider returned invalid values."
                )

            if not isclose(
                hypot(*vector),
                1.0,
                rel_tol=0.0,
                abs_tol=1e-4,
            ):
                raise ModelUnavailableError(
                    "Embedding provider returned non-normalised vectors."
                )

        return vectors

    def embed_chunks(
        self,
        chunks: tuple[DocumentChunk, ...],
    ) -> EmbeddingResult:
        """Embed source chunks while preserving provenance."""

        if not isinstance(chunks, tuple):
            raise InvalidInputError("Document chunks must be stored in a tuple.")

        if any(not isinstance(chunk, DocumentChunk) for chunk in chunks):
            raise InvalidInputError("Invalid document chunk.")

        if len({chunk.chunk_id for chunk in chunks}) != len(chunks):
            raise InvalidInputError("Duplicate document chunks are not supported.")

        started = perf_counter()

        vectors = self._encode(tuple(chunk.text for chunk in chunks))

        embedded = tuple(
            EmbeddedChunk(
                chunk=chunk,
                model_key=self.model.model_key,
                vector=vector,
            )
            for chunk, vector in zip(
                chunks,
                vectors,
                strict=True,
            )
        )

        return EmbeddingResult(
            chunks=embedded,
            model_key=self.model.model_key,
            dimension=self.model.dimension,
            elapsed_ms=(perf_counter() - started) * 1000,
        )

    def embed_query(self, query: str) -> EmbeddingVector:
        """Encode a search query in the same vector space."""

        if not isinstance(query, str) or not query.strip():
            raise InvalidInputError("Search query cannot be empty.")

        return self._encode((query,))[0]
