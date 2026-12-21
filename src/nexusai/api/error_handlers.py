"""Centralised API exception handling."""

import logging
from http import HTTPStatus
from typing import cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from nexusai.api.schemas.errors import ErrorResponse
from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    DocumentProcessingError,
    InvalidInputError,
    ModelUnavailableError,
    NexusAIError,
    RetrievalError,
    StorageError,
    UnsupportedDocumentError,
)

logger = logging.getLogger(__name__)

ERROR_STATUS_CODES: dict[type[NexusAIError], int] = {
    InvalidInputError: 400,
    DocumentNotFoundError: 404,
    UnsupportedDocumentError: 415,
    DocumentProcessingError: 422,
    ModelUnavailableError: 503,
    StorageError: 500,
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
    _request: Request,
    exception: Exception,
) -> JSONResponse:
    """Convert application exceptions into safe JSON responses."""

    error = cast(NexusAIError, exception)

    status_code = get_error_status(error)

    payload = ErrorResponse.model_validate(error.to_public_dict())

    level = logging.ERROR if status_code >= 500 else logging.WARNING

    logger.log(
        level,
        "Application error: code=%s status=%s",
        payload.code,
        status_code,
    )

    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
    )


async def handle_http_error(
    _request: Request,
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
        "HTTP error: status=%s",
        status_code,
    )

    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=error.headers,
    )


async def handle_validation_error(
    _request: Request,
    _exception: Exception,
) -> JSONResponse:
    """Return a safe request validation response."""

    logger.warning("Request validation failed")

    payload = ErrorResponse(
        code="validation_error",
        message="The request failed validation.",
    )

    return JSONResponse(
        status_code=422,
        content=payload.model_dump(mode="json"),
    )


async def handle_unexpected_error(
    _request: Request,
    exception: Exception,
) -> JSONResponse:
    """Return a generic response for unexpected failures."""

    logger.error(
        "Unexpected application error: type=%s",
        type(exception).__name__,
    )

    payload = ErrorResponse(
        code="internal_server_error",
        message="An unexpected application error occurred.",
    )

    return JSONResponse(
        status_code=500,
        content=payload.model_dump(mode="json"),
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
