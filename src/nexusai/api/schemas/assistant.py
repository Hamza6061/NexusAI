"""Universal chatbot HTTP schemas."""

from typing import Literal
from uuid import UUID

from nexusai.api.schemas.intelligence import (
    AttributeResponse,
    GenerationResponse,
    QuestionRequest,
)

ChatMode = Literal[
    "general", "documents", "web", "combined", "research", "research_library"
]


class ChatRequest(QuestionRequest):
    mode: ChatMode = "general"
    save_research: bool = False
    auto_search: bool = False
    conversation_id: UUID | None = None


class ChatCitationResponse(AttributeResponse):
    source_id: str
    citation: str
    kind: Literal["document", "web"]
    title: str
    text: str
    url: str | None
    document_id: UUID | None
    page_number: int | None
    score: float | None
    retrieved_at: str | None


class WebResultResponse(AttributeResponse):
    title: str
    url: str
    text: str
    provider: str
    retrieved_at: str


class ChatResponse(AttributeResponse):
    mode: ChatMode
    status: Literal[
        "answered",
        "insufficient_evidence",
        "invalid_citations",
    ]
    answered: bool
    answer: str
    citations: tuple[ChatCitationResponse, ...]
    citation_count: int
    web_results: tuple[WebResultResponse, ...]
    generation: GenerationResponse | None
    retrieval_ms: float
    elapsed_ms: float
    research_saved: bool = False
