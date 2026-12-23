"""Universal chatbot REST and streaming endpoints."""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, suppress
from typing import cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Send

from nexusai.api.conversation_memory import (
    ConversationDetailResponse,
    ConversationSummaryResponse,
    ConversationTitle,
    agent_conversation_context,
    conversation_context,
    conversation_detail,
    is_agent_mode,
    memory_access,
    previous_agent_mode,
)
from nexusai.api.dependencies import get_rag_service
from nexusai.api.error_handlers import get_error_status
from nexusai.api.routes.streaming import _encode_event
from nexusai.api.schemas.assistant import (
    AgentMemoryResponse,
    ChatRequest,
    ChatResponse,
    RoutingResponse,
)
from nexusai.api.tenant_workspace import workspace_usage
from nexusai.application.services.assistant import AssistantService
from nexusai.application.services.intent_router import choose_route
from nexusai.application.services.tool_agent import AgentMemoryTurn
from nexusai.core.config import Settings
from nexusai.core.exceptions import (
    ConversationConflictError,
    InvalidInputError,
    ModelUnavailableError,
    NexusAIError,
)
from nexusai.core.operations_metrics import OperationsMetrics
from nexusai.infrastructure.repositories.conversation_store import MAX_TURNS, StoredTurn
from nexusai.infrastructure.search.searxng import SearxngSearchProvider

router = APIRouter(prefix="/api/v1", tags=["Universal Assistant"])

logger = logging.getLogger(__name__)


def _check_local_request(request: Request) -> None:
    """Allow either the local workspace or the authenticated private owner."""

    settings = cast(Settings, request.app.state.settings)

    if settings.environment == "production":
        if getattr(request.state, "deployment_authenticated", False) is not True:
            raise HTTPException(status_code=403)
        return

    allowed = {"127.0.0.1", "localhost"}

    if settings.environment == "testing":
        allowed.add("testserver")

    if request.url.hostname not in allowed:
        raise HTTPException(status_code=403)

    origin = request.headers.get("origin")

    if origin is not None:
        expected = f"{request.url.scheme}://{request.url.netloc}"

        if origin != expected:
            raise HTTPException(status_code=403)

    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(status_code=403)


def _answer_once(
    request: Request,
    payload: ChatRequest,
    *,
    history: tuple[dict[str, str], ...] = (),
    agent_history: tuple[AgentMemoryTurn, ...] = (),
) -> ChatResponse:

    settings = cast(Settings, request.app.state.settings)

    cloud_settings = settings

    if payload.mode == "smart":
        raise InvalidInputError("Smart routing must be resolved before dispatch.")

    if payload.auto_search and (
        payload.mode != "general"
        or not cloud_settings.cloud_enabled
        or not cloud_settings.web_search_enabled
    ):
        raise InvalidInputError(
            "Automatic search requires enabled cloud web intelligence."
        )

    if payload.save_research and payload.mode != "research":
        raise InvalidInputError("Saving is only supported in Deep research mode.")

    if (
        payload.mode == "agent"
        or payload.mode == "agent_native"
        or payload.mode == "agent_mcp"
    ):
        from nexusai.api.agent import answer_agent

        if not cloud_settings.cloud_enabled:
            raise ModelUnavailableError("Agent mode requires cloud intelligence.")
        if payload.mode == "agent_mcp" and not cloud_settings.mcp_enabled:
            raise ModelUnavailableError("MCP connector is disabled.")
        if payload.document_id is not None or payload.page_number is not None:
            raise InvalidInputError("Agent tools do not access private documents.")
        if agent_history:
            return answer_agent(
                payload, cloud_settings.cloud_model, history=agent_history
            )
        return answer_agent(payload, cloud_settings.cloud_model)

    if payload.mode == "research":
        from nexusai.api.research import deep_research

        if payload.document_id is not None or payload.page_number is not None:
            raise InvalidInputError("Deep research only uses public web evidence.")
        return deep_research(request, payload)

    if payload.mode == "research_library":
        from nexusai.api.research import answer_saved_research

        if payload.document_id is not None or payload.page_number is not None:
            raise InvalidInputError("Saved research does not use private documents.")
        return answer_saved_research(request, payload)

    if cloud_settings.cloud_enabled and (
        payload.mode == "general"
        or (payload.mode == "web" and cloud_settings.web_search_enabled)
    ):
        from nexusai.api.cloud_chat import answer_cloud

        return answer_cloud(payload, cloud_settings.cloud_model, history=history)

    if cloud_settings.cloud_enabled and payload.mode == "combined":
        from nexusai.api.cloud_chat import answer_combined
        from nexusai.core.exceptions import ExternalSearchUnavailableError

        if not cloud_settings.web_search_enabled:
            raise ExternalSearchUnavailableError("External search is disabled.")

        return answer_combined(
            payload,
            get_rag_service(request),
            cloud_settings.cloud_model,
        )

    service = AssistantService(
        rag=get_rag_service(request),
        web_provider=(SearxngSearchProvider() if settings.web_search_enabled else None),
    )

    result = service.ask(
        payload.question,
        mode=payload.mode,
        top_k=payload.top_k,
        document_id=payload.document_id,
        page_number=payload.page_number,
        previous_question=payload.previous_question,
    )

    return ChatResponse.model_validate(result)


def _answer(request: Request, payload: ChatRequest) -> ChatResponse:
    settings = cast(Settings, request.app.state.settings)
    if payload.agent_memory and (
        payload.conversation_id is None
        or (payload.mode != "smart" and not is_agent_mode(payload.mode))
    ):
        raise InvalidInputError("Agent memory requires an agent conversation.")

    memory = None
    if payload.conversation_id is not None:
        store, owner = memory_access(request)
        identifier = str(payload.conversation_id)
        conversation = store.get(owner, identifier)
        if conversation.summary.revision >= MAX_TURNS:
            raise ConversationConflictError()
        memory = (store, owner, identifier, conversation)

    routing: RoutingResponse | None = None
    if payload.mode == "smart":
        if payload.auto_search or payload.save_research:
            raise InvalidInputError("Smart routing cannot use explicit research flags.")
        previous = (
            previous_agent_mode(memory[3])
            if payload.agent_memory and memory is not None
            else None
        )
        decision = choose_route(
            payload.question,
            document_selected=(
                payload.document_id is not None or payload.page_number is not None
            ),
            cloud_enabled=settings.cloud_enabled,
            web_enabled=settings.web_search_enabled,
            mcp_enabled=settings.mcp_enabled,
            previous_agent=(
                previous
                if previous == "agent_native" or previous == "agent_mcp"
                else None
            ),
        )
        routing = RoutingResponse(mode=decision.mode, reason=decision.reason)
        payload = payload.model_copy(
            update={"mode": decision.mode, "previous_question": None}
        )

    if memory is None:
        result = _answer_once(request, payload)
        if routing is not None:
            result = result.model_copy(update={"routing": routing})
        return result

    store, owner, identifier, conversation = memory
    search_context = payload.mode == "web" or payload.auto_search
    cloud_context = (
        settings.cloud_enabled
        and payload.mode in {"general", "web"}
        and (not search_context or settings.web_search_enabled)
        and payload.document_id is None
        and payload.page_number is None
    )
    history = (
        conversation_context(conversation, web_only=search_context)
        if cloud_context
        else ()
    )
    if payload.agent_memory and is_agent_mode(payload.mode):
        # Agent history is separate from the general/web context channel. It is
        # never read for document, web, or other non-agent routes.
        agent_history = agent_conversation_context(conversation, payload.mode)
        result = _answer_once(request, payload, agent_history=agent_history)
        if result.answered:
            result = result.model_copy(
                update={
                    "agent_memory": AgentMemoryResponse(
                        prior_turns=len(agent_history),
                        prior_tool_results=sum(
                            len(turn.tool_records) for turn in agent_history
                        ),
                    )
                }
            )
    else:
        result = _answer_once(request, payload, history=history)
    if routing is not None:
        result = result.model_copy(update={"routing": routing})
    store.append(
        owner,
        identifier,
        conversation.summary.revision,
        StoredTurn(
            question=payload.question,
            mode="auto" if payload.auto_search else payload.mode,
            document_id=str(payload.document_id) if payload.document_id else None,
            response_json=result.model_dump_json(),
            cloud_context=cloud_context and result.answered,
        ),
    )
    return result


@router.post("/conversations", status_code=201)
def create_conversation(
    request: Request, payload: ConversationTitle, response: Response
) -> ConversationSummaryResponse:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    return ConversationSummaryResponse.model_validate(
        store.create(owner, payload.title)
    )


@router.get("/conversations")
def list_conversations(
    request: Request, response: Response
) -> tuple[ConversationSummaryResponse, ...]:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    return tuple(
        ConversationSummaryResponse.model_validate(item) for item in store.list(owner)
    )


@router.get("/conversations/{conversation_id}")
def get_conversation(
    request: Request, conversation_id: UUID, response: Response
) -> ConversationDetailResponse:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    return conversation_detail(store.get(owner, str(conversation_id)))


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    request: Request,
    conversation_id: UUID,
    payload: ConversationTitle,
    response: Response,
) -> dict[str, bool]:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    store.rename(owner, str(conversation_id), payload.title)
    return {"renamed": True}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    request: Request, conversation_id: UUID, response: Response
) -> dict[str, bool]:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    store.delete(owner, str(conversation_id))
    return {"deleted": True}


@router.delete("/conversations")
def clear_conversations(request: Request, response: Response) -> dict[str, bool]:
    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    store, owner = memory_access(request)
    store.clear(owner)
    return {"deleted": True}


@router.get("/chat/capabilities")
def chat_capabilities(request: Request) -> dict[str, bool]:
    _check_local_request(request)

    settings = cast(Settings, request.app.state.settings)

    capabilities = {
        "general": True,
        "smart": True,
        "cloud_streaming": settings.cloud_enabled,
        "agent": settings.cloud_enabled,
        "agent_memory": settings.cloud_enabled,
        "agent_native": settings.cloud_enabled,
        "agent_mcp": settings.cloud_enabled and settings.mcp_enabled,
        "documents": True,
        "web": settings.web_search_enabled,
        "combined": settings.web_search_enabled,
    }
    if settings.environment == "production" and settings.private_accounts_enabled:
        capabilities["private_accounts"] = True
    return capabilities


@router.get("/chat/tools")
def chat_tools(request: Request, response: Response) -> dict[str, object]:
    """Discover approved read-only tools; no remote connectors are exposed."""
    from nexusai.application.services.tool_agent import MAX_TOOL_STEPS
    from nexusai.domain.interfaces.tool_model import tool_catalog
    from nexusai.mcp_units import CONNECTOR_ID, PROTOCOL_VERSION

    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"
    settings = cast(Settings, request.app.state.settings)
    return {
        "enabled": settings.cloud_enabled,
        "external_connectors_enabled": False,
        "mcp_enabled": settings.cloud_enabled and settings.mcp_enabled,
        "mcp_connector": (
            {
                "id": CONNECTOR_ID,
                "transport": "stdio",
                "protocol_version": PROTOCOL_VERSION,
                "tools": ["convert_units"],
            }
            if settings.cloud_enabled and settings.mcp_enabled
            else None
        ),
        "max_tool_attempts": MAX_TOOL_STEPS,
        "max_model_calls": MAX_TOOL_STEPS + 1,
        "tools": tool_catalog(
            include_mcp=settings.cloud_enabled and settings.mcp_enabled
        ),
    }


def _admit_deep_research(request: Request, payload: ChatRequest) -> None:
    if payload.mode == "research":
        ledger = workspace_usage(request)
        if ledger is not None:
            ledger.admit_request(research=True)


def _record_chat(request: Request, result: ChatResponse) -> None:
    metrics = cast(OperationsMetrics, request.app.state.operations_metrics)
    metrics.record_chat(
        mode=result.mode,
        answered=result.answered,
        routing_reason=result.routing.reason if result.routing is not None else None,
        agent_model_calls=result.agent_model_calls,
        tool_steps=tuple((step.tool, step.status) for step in result.agent_steps),
    )


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: Request,
    payload: ChatRequest,
    response: Response,
) -> ChatResponse:

    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"

    _admit_deep_research(request, payload)
    result = _answer(request, payload)
    _record_chat(request, result)
    return result


def _can_stream_cloud(settings: Settings, payload: ChatRequest) -> bool:
    return (
        settings.cloud_enabled
        and payload.mode == "general"
        and not payload.auto_search
        and not payload.save_research
        and not payload.agent_memory
        and payload.document_id is None
        and payload.page_number is None
    )


async def _live_chat(
    request: Request, payload: ChatRequest, settings: Settings
) -> AsyncGenerator[str, None]:
    from nexusai.api.cloud_chat import stream_cloud

    memory = None
    history: tuple[dict[str, str], ...] = ()
    if payload.conversation_id is not None:
        store, owner = await run_in_threadpool(memory_access, request)
        identifier = str(payload.conversation_id)
        conversation = await run_in_threadpool(store.get, owner, identifier)
        revision = conversation.summary.revision
        if revision >= MAX_TURNS:
            raise ConversationConflictError()
        history = conversation_context(conversation)
        memory = (store, owner, identifier, revision)

    # One producer owns the upstream HTTP connection. A bounded queue supplies
    # backpressure and lets the downstream connection send periodic heartbeats.
    queue: asyncio.Queue[str | ChatResponse | Exception | None] = asyncio.Queue(
        maxsize=8
    )

    async def produce() -> None:
        try:
            async with aclosing(
                stream_cloud(payload, settings.cloud_model, history=history)
            ) as events:
                async for event in events:
                    await queue.put(event)
            await queue.put(None)
        except Exception as error:
            await queue.put(error)

    producer = asyncio.create_task(produce())
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=2.0)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if isinstance(event, Exception):
                raise event
            if event is None:
                raise ModelUnavailableError("Cloud stream ended without a result.")
            if isinstance(event, str):
                yield _encode_event("delta", {"text": event})
                continue

            if memory is not None:
                store, owner, identifier, revision = memory
                await run_in_threadpool(
                    store.append,
                    owner,
                    identifier,
                    revision,
                    StoredTurn(
                        question=payload.question,
                        mode=payload.mode,
                        document_id=None,
                        response_json=event.model_dump_json(),
                        cloud_context=event.answered,
                    ),
                )
            _record_chat(request, event)
            yield _encode_event("result", event.model_dump(mode="json"))
            return
    finally:
        producer.cancel()
        with suppress(asyncio.CancelledError):
            await producer


class _ClosingStreamingResponse(StreamingResponse):
    """Close the generator promptly even if sending to a client fails."""

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            if isinstance(self.body_iterator, AsyncGenerator):
                await self.body_iterator.aclose()


async def _stream_chat(
    request: Request,
    payload: ChatRequest,
) -> AsyncIterator[str]:

    yield _encode_event("processing", {"status": "processing"})

    task: asyncio.Task[ChatResponse] | None = None

    try:
        settings = cast(Settings, request.app.state.settings)
        if _can_stream_cloud(settings, payload):
            async with aclosing(_live_chat(request, payload, settings)) as events:
                async for event in events:
                    yield event
            return

        task = asyncio.create_task(run_in_threadpool(_answer, request, payload))
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=2.0)

            if not done:
                yield ": keep-alive\n\n"

        result = await task

        _record_chat(request, result)
        yield _encode_event("result", result.model_dump(mode="json"))

    except NexusAIError as error:
        cast(
            OperationsMetrics, request.app.state.operations_metrics
        ).record_chat_stream_error()
        yield _encode_event(
            "error",
            {
                "status_code": get_error_status(error),
                "error": error.to_public_dict(),
            },
        )

    except Exception as error:
        cast(
            OperationsMetrics, request.app.state.operations_metrics
        ).record_chat_stream_error()
        logger.error(
            "Chat request failed: type=%s",
            type(error).__name__,
        )

        yield _encode_event(
            "error",
            {
                "status_code": 500,
                "error": {
                    "code": "internal_server_error",
                    "message": "The chatbot could not complete the request.",
                },
            },
        )

    finally:
        if task is not None:
            if not task.done():
                task.cancel()

            with suppress(asyncio.CancelledError, Exception):
                await task


@router.post("/chat/stream", response_class=StreamingResponse)
async def stream_chat(
    request: Request,
    payload: ChatRequest,
) -> StreamingResponse:

    _check_local_request(request)
    await run_in_threadpool(_admit_deep_research, request, payload)

    return _ClosingStreamingResponse(
        _stream_chat(request, payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/research-library", status_code=204)
def clear_research_library(request: Request) -> Response:
    """Remove saved research for the requesting local capability only."""
    from nexusai.api.research import research_access

    _check_local_request(request)
    research_access(request).clear()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
