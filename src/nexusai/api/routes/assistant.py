"""Universal chatbot REST and streaming endpoints."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from nexusai.api.dependencies import get_rag_service
from nexusai.api.error_handlers import get_error_status
from nexusai.api.routes.streaming import _encode_event
from nexusai.api.schemas.assistant import ChatRequest, ChatResponse
from nexusai.application.services.assistant import AssistantService
from nexusai.core.config import Settings
from nexusai.core.exceptions import NexusAIError
from nexusai.infrastructure.search.searxng import SearxngSearchProvider

router = APIRouter(prefix="/api/v1", tags=["Universal Assistant"])

logger = logging.getLogger(__name__)


def _check_local_request(request: Request) -> None:
    """Limit chatbot requests to the intended local browser origin."""

    settings = cast(Settings, request.app.state.settings)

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


def _answer(
    request: Request,
    payload: ChatRequest,
) -> ChatResponse:

    settings = cast(Settings, request.app.state.settings)

    cloud_settings = cast(Settings, request.app.state.settings)

    if payload.auto_search and (
        payload.mode != "general"
        or not cloud_settings.cloud_enabled
        or not cloud_settings.web_search_enabled
    ):
        from nexusai.core.exceptions import InvalidInputError

        raise InvalidInputError(
            "Automatic search requires enabled cloud web intelligence."
        )

    if cloud_settings.cloud_enabled and (
        payload.mode == "general"
        or (payload.mode == "web" and cloud_settings.web_search_enabled)
    ):
        from nexusai.api.cloud_chat import answer_cloud

        return answer_cloud(payload, cloud_settings.cloud_model)

    service = AssistantService(
        rag=get_rag_service(request),
        web_provider=(SearxngSearchProvider() if settings.web_search_enabled else None),
    )

    result = service.ask(
        payload.question,
        mode=payload.mode,
        top_k=payload.top_k,
        document_id=payload.document_id,
        previous_question=payload.previous_question,
    )

    return ChatResponse.model_validate(result)


@router.get("/chat/capabilities")
def chat_capabilities(request: Request) -> dict[str, bool]:
    _check_local_request(request)

    settings = cast(Settings, request.app.state.settings)

    return {
        "general": True,
        "documents": True,
        "web": settings.web_search_enabled,
        "combined": settings.web_search_enabled,
    }


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: Request,
    payload: ChatRequest,
    response: Response,
) -> ChatResponse:

    _check_local_request(request)
    response.headers["Cache-Control"] = "no-store"

    return _answer(request, payload)


async def _stream_chat(
    request: Request,
    payload: ChatRequest,
) -> AsyncIterator[str]:

    yield _encode_event("processing", {"status": "processing"})

    task = asyncio.create_task(run_in_threadpool(_answer, request, payload))

    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=2.0)

            if not done:
                yield ": keep-alive\n\n"

        result = await task

        yield _encode_event("result", result.model_dump(mode="json"))

    except NexusAIError as error:
        yield _encode_event(
            "error",
            {
                "status_code": get_error_status(error),
                "error": error.to_public_dict(),
            },
        )

    except Exception as error:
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

    return StreamingResponse(
        _stream_chat(request, payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
