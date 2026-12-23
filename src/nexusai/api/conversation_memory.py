"""Local conversation access and bounded cloud context construction."""

from hashlib import sha256
from typing import cast
from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from nexusai.api.schemas.assistant import ChatResponse
from nexusai.api.tenant_workspace import workspace_context
from nexusai.core.config import Settings
from nexusai.core.exceptions import MemoryAccessError
from nexusai.infrastructure.repositories.conversation_store import (
    Conversation,
    SQLiteConversationStore,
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
