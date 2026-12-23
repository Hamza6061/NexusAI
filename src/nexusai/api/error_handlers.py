"""Centralised API exception handling."""

import logging
from http import HTTPStatus
from typing import cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from nexusai.api.middleware import build_trace_headers
from nexusai.api.schemas.errors import ErrorResponse
from nexusai.core.exceptions import (
    ConfigurationError,
    ConversationConflictError,
    ConversationNotFoundError,
    DocumentNotFoundError,
    DocumentProcessingError,
    ExternalSearchUnavailableError,
    InvalidInputError,
    MemoryAccessError,
    ModelUnavailableError,
    NexusAIError,
    ResearchAccessError,
    ResearchLimitError,
    RetrievalError,
    StorageError,
    UnsupportedDocumentError,
    UsageLimitError,
    UsageUnavailableError,
)

logger = logging.getLogger(__name__)

ERROR_STATUS_CODES: dict[type[NexusAIError], int] = {
    InvalidInputError: 400,
    DocumentNotFoundError: 404,
    ConversationNotFoundError: 404,
    ConversationConflictError: 409,
    MemoryAccessError: 403,
    UnsupportedDocumentError: 415,
    DocumentProcessingError: 422,
    ModelUnavailableError: 503,
    ExternalSearchUnavailableError: 503,
    StorageError: 500,
    ResearchAccessError: 403,
    ResearchLimitError: 409,
    UsageLimitError: 429,
    UsageUnavailableError: 503,
    RetrievalError: 500,
    ConfigurationError: 500,
}


def get_error_status(error: NexusAIError) -> int:
    """Translate an application exception into an HTTP status."""

    for error_type, status_code in ERROR_STATUS_CODES.items():
        if isinstance(error, error_type):
            return status_code

    return 500


async def handle_nexusai_error(
    request: Request,
    exception: Exception,
) -> JSONResponse:
    """Convert application exceptions into safe JSON responses."""

    error = cast(NexusAIError, exception)

    status_code = get_error_status(error)

    payload = ErrorResponse.model_validate(error.to_public_dict())

    level = logging.ERROR if status_code >= 500 else logging.WARNING

    logger.log(
        level,
        "Application error: code=%s status=%s request_id=%s",
        payload.code,
        status_code,
        getattr(request.state, "request_id", "unavailable"),
    )

    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
    )


async def handle_http_error(
    request: Request,
    exception: Exception,
) -> Response:
    """Return a standardised HTTP error response."""

    error = cast(StarletteHTTPException, exception)
    status_code = error.status_code

    if status_code < 200 or status_code in (204, 205, 304):
        return Response(
            status_code=status_code,
            headers=error.headers,
        )

    try:
        message = HTTPStatus(status_code).phrase
    except ValueError:
        message = "HTTP request failed."

    payload = ErrorResponse(
        code=f"http_{status_code}",
        message=message,
    )

    level = logging.ERROR if status_code >= 500 else logging.WARNING

    logger.log(
        level,
        "HTTP error: status=%s request_id=%s",
        status_code,
        getattr(request.state, "request_id", "unavailable"),
    )

    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=error.headers,
    )


async def handle_validation_error(
    request: Request,
    _exception: Exception,
) -> JSONResponse:
    """Return a safe request validation response."""

    logger.warning(
        "Request validation failed: request_id=%s",
        getattr(request.state, "request_id", "unavailable"),
    )

    payload = ErrorResponse(
        code="validation_error",
        message="The request failed validation.",
    )

    return JSONResponse(
        status_code=422,
        content=payload.model_dump(mode="json"),
    )


async def handle_unexpected_error(
    request: Request,
    exception: Exception,
) -> JSONResponse:
    """Return a generic response for unexpected failures."""

    logger.error(
        "Unexpected application error: type=%s request_id=%s",
        type(exception).__name__,
        getattr(request.state, "request_id", "unavailable"),
    )

    payload = ErrorResponse(
        code="internal_server_error",
        message="An unexpected application error occurred.",
    )

    request_id = getattr(request.state, "request_id", None)
    started_at = getattr(request.state, "request_started_at", None)

    headers: dict[str, str] = {}

    if isinstance(request_id, str) and isinstance(started_at, float):
        headers = build_trace_headers(
            request_id,
            started_at,
        )

    return JSONResponse(
        status_code=500,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all centralised API exception handlers."""

    app.add_exception_handler(
        NexusAIError,
        handle_nexusai_error,
    )

    app.add_exception_handler(
        StarletteHTTPException,
        handle_http_error,
    )

    app.add_exception_handler(
        RequestValidationError,
        handle_validation_error,
    )

    app.add_exception_handler(
        Exception,
        handle_unexpected_error,
    )
