"""Document intelligence request and response schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RetrievalOptions(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    top_k: int = Field(default=5, ge=1, le=20, strict=True)
    document_id: UUID | None = None
    page_number: int | None = Field(default=None, ge=1, strict=True)


class SearchRequest(RetrievalOptions):
    query: str = Field(min_length=1, max_length=1000)


class QuestionRequest(RetrievalOptions):
    question: str = Field(min_length=1, max_length=1000)
    previous_question: str | None = Field(
        default=None,
        min_length=1,
        max_length=400,
    )


class AttributeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DocumentResponse(AttributeResponse):
    document_id: UUID
    filename: str
    format: Literal["pdf", "txt"]
    size_bytes: int
    sha256: str
    created_at: datetime


class StoredDocumentResponse(AttributeResponse):
    document: DocumentResponse
    chunk_count: int


class DocumentCatalogueResponse(BaseModel):
    documents: tuple[StoredDocumentResponse, ...]
    document_count: int


class IndexingResponse(AttributeResponse):
    document: DocumentResponse
    chunk_count: int
    reused: bool
    elapsed_ms: float


class ChunkResponse(AttributeResponse):
    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_number: int
    start_offset: int
    end_offset: int
    text: str
    sha256: str


class SearchHitResponse(AttributeResponse):
    document: DocumentResponse
    chunk: ChunkResponse
    score: float


class SearchResponse(AttributeResponse):
    hits: tuple[SearchHitResponse, ...]
    result_count: int
    elapsed_ms: float


class CitationResponse(AttributeResponse):
    citation: str
    source_id: str
    document_id: UUID
    chunk_id: UUID
    filename: str
    page_number: int
    start_offset: int
    end_offset: int
    score: float
    text: str


class GenerationResponse(AttributeResponse):
    model_key: str
    input_tokens: int
    output_tokens: int
    elapsed_ms: float
    load_ms: float
    tokens_per_second: float


class AnswerResponse(AttributeResponse):
    status: Literal[
        "answered",
        "insufficient_evidence",
        "invalid_citations",
    ]
    answered: bool
    answer: str
    citations: tuple[CitationResponse, ...]
    citation_count: int
    retrieved_count: int
    selected_count: int
    retrieval_ms: float
    context_ms: float
    elapsed_ms: float
    generation: GenerationResponse | None
