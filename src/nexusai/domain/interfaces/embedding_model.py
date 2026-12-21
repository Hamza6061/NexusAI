"""Domain contract for semantic embedding models."""

from typing import Protocol

type EmbeddingVector = tuple[float, ...]


class EmbeddingModel(Protocol):
    """Interface implemented by semantic embedding providers."""

    @property
    def model_key(self) -> str:
        """Return the versioned model identifier."""
        ...

    @property
    def dimension(self) -> int:
        """Return the embedding dimension."""
        ...

    def encode(
        self,
        texts: tuple[str, ...],
    ) -> tuple[EmbeddingVector, ...]:
        """Generate ordered, normalised embeddings."""
        ...
