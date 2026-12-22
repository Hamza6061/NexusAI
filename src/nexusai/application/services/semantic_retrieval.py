"""Semantic retrieval orchestration."""

from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from nexusai.application.services.document_embedding import (
    DocumentEmbeddingService,
)
from nexusai.application.services.hybrid_retrieval import (
    candidate_limit,
    rerank_candidates,
)
from nexusai.core.exceptions import ConfigurationError
from nexusai.domain.interfaces.vector_store import (
    SearchHit,
    VectorStore,
)


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """Ranked source chunks and retrieval performance."""

    hits: tuple[SearchHit, ...]
    elapsed_ms: float

    @property
    def result_count(self) -> int:
        return len(self.hits)


@dataclass(frozen=True, slots=True)
class SemanticRetrievalService:
    """Coordinate query embedding and vector retrieval."""

    embedding_service: DocumentEmbeddingService
    vector_store: VectorStore
    hybrid: bool = False

    def __post_init__(self) -> None:
        model = self.embedding_service.model

        if (
            model.model_key != self.vector_store.model_key
            or model.dimension != self.vector_store.dimension
        ):
            raise ConfigurationError(
                "Embedding model and vector index are incompatible."
            )

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        document_id: UUID | None = None,
        page_number: int | None = None,
    ) -> RetrievalResult:

        started = perf_counter()

        vector = self.embedding_service.embed_query(query)

        hits = self.vector_store.search(
            vector,
            top_k=candidate_limit(top_k) if self.hybrid else top_k,
            document_id=document_id,
            page_number=page_number,
        )

        if self.hybrid:
            hits = rerank_candidates(query, hits, top_k=top_k)

        return RetrievalResult(
            hits=hits,
            elapsed_ms=(perf_counter() - started) * 1000,
        )
