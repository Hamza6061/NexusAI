"""Exact cosine similarity retrieval using FAISS."""

from importlib import import_module
from math import hypot, isclose, isfinite
from threading import RLock
from typing import Protocol, cast
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    RetrievalError,
    StorageError,
)
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.domain.interfaces.embedding_model import EmbeddingVector
from nexusai.domain.interfaces.vector_store import SearchHit

DEFAULT_MAX_VECTORS = 50_000


class _FlatIndex(Protocol):
    """Typed boundary around the native FAISS index."""

    @property
    def ntotal(self) -> int: ...

    def add(
        self,
        vectors: NDArray[np.float32],
    ) -> None: ...

    def search(
        self,
        query: NDArray[np.float32],
        k: int,
    ) -> tuple[NDArray[np.float32], NDArray[np.int64]]: ...


def _positive_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class FaissVectorStore:
    """Thread-safe in-memory exact cosine similarity index."""

    def __init__(
        self,
        *,
        dimension: int,
        model_key: str,
        max_vectors: int = DEFAULT_MAX_VECTORS,
    ) -> None:

        if not _positive_integer(dimension):
            raise ConfigurationError("Invalid vector dimension.")

        if not _positive_integer(max_vectors):
            raise ConfigurationError("Invalid vector capacity.")

        if not isinstance(model_key, str) or not model_key.strip():
            raise ConfigurationError("Invalid embedding model identifier.")

        self._dimension = dimension
        self._model_key = model_key
        self._max_vectors = max_vectors

        self._records: list[DocumentChunk] = []
        self._ids: set[UUID] = set()
        self._lock = RLock()

        try:
            faiss = import_module("faiss")

            self._index = cast(
                _FlatIndex,
                faiss.IndexFlatIP(dimension),
            )

        except Exception as error:
            raise StorageError("Unable to initialise the FAISS index.") from error

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def model_key(self) -> str:
        return self._model_key

    def _check_consistency(self) -> None:
        if self._index.ntotal != len(self._records):
            raise StorageError("Vector index and metadata are inconsistent.")

    @property
    def count(self) -> int:
        with self._lock:
            self._check_consistency()
            return len(self._records)

    def _validate_vector(
        self,
        vector: EmbeddingVector,
    ) -> None:

        if not isinstance(vector, tuple) or len(vector) != self.dimension:
            raise InvalidInputError("Invalid vector dimensions.")

        if any(not isinstance(value, float) or not isfinite(value) for value in vector):
            raise InvalidInputError("Invalid vector values.")

        if not isclose(
            hypot(*vector),
            1.0,
            rel_tol=0.0,
            abs_tol=1e-4,
        ):
            raise InvalidInputError("Vectors must be L2 normalised.")

    def add(
        self,
        chunks: tuple[EmbeddedChunk, ...],
    ) -> None:
        """Validate an entire batch before inserting vectors."""

        if not isinstance(chunks, tuple):
            raise InvalidInputError("Invalid embedding collection.")

        with self._lock:
            self._check_consistency()

            if not chunks:
                return

            if len(self._records) + len(chunks) > self._max_vectors:
                raise StorageError("Vector index capacity exceeded.")

            new_ids: set[UUID] = set()
            records: list[DocumentChunk] = []
            vectors: list[EmbeddingVector] = []

            for embedded in chunks:
                if not isinstance(embedded, EmbeddedChunk):
                    raise InvalidInputError("Invalid embedded chunk.")

                if not isinstance(embedded.chunk, DocumentChunk):
                    raise InvalidInputError("Invalid source chunk.")

                if embedded.model_key != self.model_key:
                    raise InvalidInputError("Embedding model does not match the index.")

                chunk_id = embedded.chunk.chunk_id

                if chunk_id in self._ids or chunk_id in new_ids:
                    raise InvalidInputError("Duplicate chunk identifier.")

                self._validate_vector(embedded.vector)

                new_ids.add(chunk_id)
                records.append(embedded.chunk)
                vectors.append(embedded.vector)

            matrix = np.ascontiguousarray(
                vectors,
                dtype=np.float32,
            )

            try:
                self._index.add(matrix)

            except Exception as error:
                raise StorageError("FAISS vector insertion failed.") from error

            self._records.extend(records)
            self._ids.update(new_ids)

            self._check_consistency()

    def search(
        self,
        query: EmbeddingVector,
        *,
        top_k: int = 5,
        document_id: UUID | None = None,
        page_number: int | None = None,
    ) -> tuple[SearchHit, ...]:
        """Retrieve the highest-scoring matching source chunks."""

        self._validate_vector(query)

        if not _positive_integer(top_k):
            raise InvalidInputError("Invalid retrieval limit.")

        if document_id is not None and not isinstance(document_id, UUID):
            raise InvalidInputError("Invalid document filter.")

        if page_number is not None and not _positive_integer(page_number):
            raise InvalidInputError("Invalid page filter.")

        with self._lock:
            self._check_consistency()

            count = len(self._records)

            if count == 0:
                return ()

            # Retrieve all candidates when filtering so that
            # relevant results below the global top-k are not lost.
            candidate_count = (
                count
                if document_id is not None or page_number is not None
                else min(top_k, count)
            )

            matrix = np.ascontiguousarray(
                [query],
                dtype=np.float32,
            )

            try:
                scores, positions = self._index.search(
                    matrix,
                    candidate_count,
                )

            except Exception as error:
                raise RetrievalError("FAISS similarity search failed.") from error

            hits: list[SearchHit] = []

            for raw_score, raw_position in zip(
                scores[0],
                positions[0],
                strict=True,
            ):
                position = int(raw_position)
                score = float(raw_score)

                if not 0 <= position < count or not isfinite(score):
                    raise RetrievalError("FAISS returned an invalid search result.")

                chunk = self._records[position]

                if document_id is not None and chunk.document_id != document_id:
                    continue

                if page_number is not None and chunk.page_number != page_number:
                    continue

                hits.append(
                    SearchHit(
                        chunk=chunk,
                        score=max(-1.0, min(1.0, score)),
                    )
                )

                if len(hits) == top_k:
                    break

            return tuple(hits)
