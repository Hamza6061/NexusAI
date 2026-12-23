"""Universal chatbot HTTP schemas."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from nexusai.api.schemas.intelligence import (
    AttributeResponse,
    GenerationResponse,
    QuestionRequest,
)
from nexusai.application.services.intent_router import RoutedMode, RoutingReason

ChatMode = Literal[
    "general",
    "documents",
    "web",
    "combined",
    "research",
    "research_library",
    "agent",
    "agent_native",
    "agent_mcp",
]


class ChatRequest(QuestionRequest):
    mode: ChatMode | Literal["smart"] = "general"
    save_research: bool = False
    auto_search: bool = False
    conversation_id: UUID | None = None
    agent_memory: bool = False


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


class AgentStepResponse(AttributeResponse):
    tool: Literal["calculate", "describe_numbers", "convert_units"]
    arguments: str
    result: str
    status: Literal["completed", "rejected"]


class AgentMemoryResponse(AttributeResponse):
    prior_turns: int = Field(ge=0, le=4)
    prior_tool_results: int = Field(ge=0, le=12)


class RoutingResponse(AttributeResponse):
    mode: RoutedMode
    reason: RoutingReason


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
    agent_steps: tuple[AgentStepResponse, ...] = ()
    agent_model_calls: int = 0
    routing: RoutingResponse | None = None
    agent_memory: AgentMemoryResponse | None = None
