"""Unified persistent document intelligence workflow."""

from dataclasses import dataclass
from threading import RLock
from time import perf_counter
from uuid import UUID

from nexusai.application.services.document_embedding import (
    DocumentEmbeddingService,
)
from nexusai.application.services.document_ingestion import (
    DocumentIngestionService,
)
from nexusai.application.services.semantic_retrieval import (
    SemanticRetrievalService,
)
from nexusai.application.services.text_chunking import TextChunker
from nexusai.domain.entities.document import Document
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.interfaces.knowledge_repository import (
    KnowledgeRepository,
    StoredDocument,
)


@dataclass(frozen=True, slots=True)
class IndexingResult:
    """Result of registering or reusing a document."""

    document: Document
    chunk_count: int
    reused: bool
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class DocumentSearchHit:
    """Search result enriched with original document metadata."""

    document: Document
    chunk: DocumentChunk
    score: float


@dataclass(frozen=True, slots=True)
class DocumentSearchResult:
    """Ranked document intelligence search results."""

    hits: tuple[DocumentSearchHit, ...]
    elapsed_ms: float

    @property
    def result_count(self) -> int:
        return len(self.hits)


class DocumentIntelligenceService:
    """Coordinate persistent indexing and document retrieval."""

    def __init__(
        self,
        *,
        ingestion: DocumentIngestionService,
        chunker: TextChunker,
        embedding: DocumentEmbeddingService,
        repository: KnowledgeRepository,
        hybrid_retrieval: bool = False,
    ) -> None:

        self._ingestion = ingestion
        self._chunker = chunker
        self._embedding = embedding
        self._repository = repository
        self._hybrid_retrieval = hybrid_retrieval
        self._retrieval: SemanticRetrievalService | None = None
        self._lock = RLock()

    def index_document(
        self,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        """Validate, deduplicate, extract, embed and persist."""

        started = perf_counter()

        with self._lock:
            document = self._ingestion.validator.validate(
                filename,
                content,
            )

            existing = self._repository.find_document(document.sha256)

            if existing is not None:
                return IndexingResult(
                    document=existing.document,
                    chunk_count=existing.chunk_count,
                    reused=True,
                    elapsed_ms=(perf_counter() - started) * 1000,
                )

            ingestion = self._ingestion.extract_validated(
                document,
                content,
            )

            chunking = self._chunker.chunk(ingestion.parsed_document)

            embeddings = self._embedding.embed_chunks(chunking.chunks)

            self._repository.save_document(
                document,
                embeddings.chunks,
            )

            # SQLite is the source of truth. Rebuild lazily
            # after a successful transaction.
            self._retrieval = None

            return IndexingResult(
                document=document,
                chunk_count=embeddings.vector_count,
                reused=False,
                elapsed_ms=(perf_counter() - started) * 1000,
            )

    def list_documents(self) -> tuple[StoredDocument, ...]:
        """Return the persistent document catalogue."""
        with self._lock:
            return self._repository.list_documents()

    def refresh_index(self) -> None:
        """Invalidate the current cache for the next search."""

        with self._lock:
            self._retrieval = None

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        document_id: UUID | None = None,
        page_number: int | None = None,
    ) -> DocumentSearchResult:
        """Retrieve relevant chunks and their source metadata."""

        started = perf_counter()

        with self._lock:
            if self._retrieval is None:
                self._retrieval = SemanticRetrievalService(
                    embedding_service=self._embedding,
                    vector_store=self._repository.rebuild_index(),
                    hybrid=self._hybrid_retrieval,
                )

            result = self._retrieval.search(
                query,
                top_k=top_k,
                document_id=document_id,
                page_number=page_number,
            )

            metadata: dict[UUID, Document] = {}
            hits: list[DocumentSearchHit] = []

            for hit in result.hits:
                source_id = hit.chunk.document_id

                if source_id not in metadata:
                    stored = self._repository.get_document(source_id)

                    metadata[source_id] = stored.document

                hits.append(
                    DocumentSearchHit(
                        document=metadata[source_id],
                        chunk=hit.chunk,
                        score=hit.score,
                    )
                )

            return DocumentSearchResult(
                hits=tuple(hits),
                elapsed_ms=(perf_counter() - started) * 1000,
            )
