"""Citation-safe streaming responses using server-sent events."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import suppress

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from nexusai.api.error_handlers import get_error_status
from nexusai.api.routes.intelligence import answer_question
from nexusai.api.schemas.intelligence import QuestionRequest
from nexusai.core.exceptions import NexusAIError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["Streaming Intelligence"],
)

HEARTBEAT_SECONDS = 2.0


def _encode_event(
    event: str,
    payload: dict[str, object],
) -> str:
    """Serialize one complete server-sent event."""

    data = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
    )

    return f"event: {event}\ndata: {data}\n\n"


async def _stream_answer(
    request: Request,
    payload: QuestionRequest,
) -> AsyncIterator[str]:
    """Report progress and deliver only citation-validated answers."""

    yield _encode_event(
        "processing",
        {"status": "processing"},
    )

    task = asyncio.create_task(
        run_in_threadpool(
            answer_question,
            request,
            payload,
        )
    )

    try:
        while not task.done():
            done, _ = await asyncio.wait(
                {task},
                timeout=HEARTBEAT_SECONDS,
            )

            if not done:
                yield ": keep-alive\n\n"

        result = await task

        yield _encode_event(
            "result",
            result.model_dump(mode="json"),
        )

    except NexusAIError as error:
        status = get_error_status(error)

        logger.warning(
            "Streaming application error: status=%s request_id=%s",
            status,
            getattr(request.state, "request_id", "unavailable"),
        )

        yield _encode_event(
            "error",
            {
                "status_code": status,
                "error": error.to_public_dict(),
            },
        )

    except Exception as error:
        logger.error(
            "Streaming failure: type=%s request_id=%s",
            type(error).__name__,
            getattr(request.state, "request_id", "unavailable"),
        )

        yield _encode_event(
            "error",
            {
                "status_code": 500,
                "error": {
                    "code": "internal_server_error",
                    "message": "An unexpected application error occurred.",
                },
            },
        )

    finally:
        if not task.done():
            task.cancel()

        with suppress(asyncio.CancelledError, Exception):
            await task


@router.post(
    "/ask/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Stream processing, heartbeat and result events.",
            "content": {"text/event-stream": {}},
        },
    },
)
async def stream_question(
    request: Request,
    payload: QuestionRequest,
) -> StreamingResponse:
    """Stream a grounded question-answering operation."""

    return StreamingResponse(
        _stream_answer(request, payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
