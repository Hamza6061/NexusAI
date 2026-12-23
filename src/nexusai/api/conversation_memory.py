"""Local conversation access and bounded cloud context construction."""

from hashlib import sha256
from typing import Literal, TypeGuard, cast
from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from nexusai.api.schemas.assistant import ChatResponse
from nexusai.api.tenant_workspace import workspace_context
from nexusai.application.services.tool_agent import (
    MAX_AGENT_MEMORY_BYTES,
    MAX_AGENT_MEMORY_TURNS,
    MAX_TOOL_STEPS,
    AgentMemoryTurn,
    ToolStep,
    agent_memory_size,
)
from nexusai.core.config import Settings
from nexusai.core.exceptions import MemoryAccessError
from nexusai.infrastructure.repositories.conversation_store import (
    Conversation,
    SQLiteConversationStore,
    StoredTurn,
)

MAX_CONTEXT_CHARACTERS = 6000
MAX_CONTEXT_TURNS = 6


class ConversationTitle(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)


class ConversationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    updated_at: str
    revision: int


class ConversationTurnResponse(BaseModel):
    question: str
    mode: str
    document_id: str | None
    response: ChatResponse


class ConversationDetailResponse(BaseModel):
    summary: ConversationSummaryResponse
    turns: tuple[ConversationTurnResponse, ...]


def memory_access(request: Request) -> tuple[SQLiteConversationStore, str]:
    """Browser capability partition within local or authenticated private access."""
    settings = cast(Settings, request.app.state.settings)
    if settings.environment == "production" and (
        getattr(request.state, "deployment_authenticated", False) is not True
    ):
        raise MemoryAccessError()

    context = workspace_context(request)
    if context is not None:
        context.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        owner = sha256(context.account_id.encode()).hexdigest()
        return SQLiteConversationStore(
            context.data_dir / "database" / "conversations.sqlite3"
        ), owner

    token = request.headers.get("X-NexusAI-Memory", "")
    if len(token) != 36:
        raise MemoryAccessError()
    try:
        parsed = UUID(token)
    except ValueError as error:
        raise MemoryAccessError() from error
    if parsed.version != 4:
        raise MemoryAccessError()

    owner = sha256(str(parsed).encode()).hexdigest()
    store = SQLiteConversationStore(
        settings.data_dir / "database" / "conversations.sqlite3"
    )
    return store, owner


def conversation_detail(conversation: Conversation) -> ConversationDetailResponse:
    return ConversationDetailResponse(
        summary=ConversationSummaryResponse.model_validate(conversation.summary),
        turns=tuple(
            ConversationTurnResponse(
                question=turn.question,
                mode=turn.mode,
                document_id=turn.document_id,
                response=ChatResponse.model_validate_json(turn.response_json),
            )
            for turn in conversation.turns
        ),
    )


def conversation_context(
    conversation: Conversation, *, web_only: bool = False
) -> tuple[dict[str, str], ...]:
    """Reuse eligible cloud turns without exposing document or private chat history.

    Search-enabled requests only receive previously eligible web/automatic turns.
    General cloud requests may reuse those turns as well as general cloud chat.
    Legacy turns excluded from cloud context remain excluded.
    """
    allowed_modes = {"web", "auto"} if web_only else {"general", "web", "auto"}
    remaining = MAX_CONTEXT_CHARACTERS
    selected: list[dict[str, str]] = []
    for turn in reversed(conversation.turns):
        if (
            not turn.cloud_context
            or turn.mode not in allowed_modes
            or turn.document_id is not None
        ):
            continue
        response = ChatResponse.model_validate_json(turn.response_json)
        if (
            not response.answered
            or response.mode not in {"general", "web"}
            or any(source.kind == "document" for source in response.citations)
        ):
            continue
        question = turn.question[:1000]
        # Preserve enough of a recent research report for ordinal follow-ups.
        # Older turns still use the smaller limit within the same total budget.
        answer_limit = 4500 if not selected and turn.mode in {"web", "auto"} else 1800
        answer = response.answer[:answer_limit]
        size = len(question) + len(answer)
        if size > remaining or len(selected) >= MAX_CONTEXT_TURNS:
            break
        remaining -= size
        selected.append({"question": question, "answer": answer})
    return tuple(reversed(selected))


AgentMode = Literal["agent", "agent_native", "agent_mcp"]


def is_agent_mode(mode: str) -> TypeGuard[AgentMode]:
    return mode in {"agent", "agent_native", "agent_mcp"}


def _eligible_agent_response(turn: StoredTurn, mode: AgentMode) -> ChatResponse | None:
    # The response marker is written only by the authenticated server on an
    # opted-in turn. Absence means legacy/stateless, never reusable.
    if turn.mode != mode or turn.document_id is not None or turn.cloud_context:
        return None
    response = ChatResponse.model_validate_json(turn.response_json)
    if (
        response.mode != mode
        or not response.answered
        or response.status != "answered"
        or response.agent_memory is None
        or response.citations
        or response.web_results
    ):
        return None
    return response


def previous_agent_mode(conversation: Conversation) -> AgentMode | None:
    """Consider only the immediately preceding eligible agent turn."""
    if not conversation.turns:
        return None
    turn = conversation.turns[-1]
    mode = turn.mode
    if is_agent_mode(mode) and _eligible_agent_response(turn, mode) is not None:
        return mode
    return None


def agent_conversation_context(
    conversation: Conversation, mode: AgentMode
) -> tuple[AgentMemoryTurn, ...]:
    """Bound a contiguous same-mode, opted-in suffix of the conversation.

    An intervening non-agent, stateless, or differently scoped turn ends the
    chain. Keep only completed local tool records, not rejected arguments or
    opaque provider protocol state. Never use client-provided previous_question.
    """
    selected: tuple[AgentMemoryTurn, ...] = ()
    for turn in reversed(conversation.turns):
        if len(selected) >= MAX_AGENT_MEMORY_TURNS:
            break
        response = _eligible_agent_response(turn, mode)
        if response is None:
            break
        records = tuple(
            ToolStep(step.tool, step.arguments, step.result, step.status)
            for step in response.agent_steps[:MAX_TOOL_STEPS]
            if step.status == "completed"
            and (step.tool != "convert_units" or mode == "agent_mcp")
        )
        # Prefer intact, recent tool evidence; do not split JSON results.
        candidate = (
            AgentMemoryTurn(turn.question[:1000], response.answer[:1500], records),
            *selected,
        )
        if agent_memory_size(candidate) > MAX_AGENT_MEMORY_BYTES:
            break
        selected = candidate
    return selected
