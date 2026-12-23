"""Integration tests for the NexusAI API foundation."""

import logging
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr

from nexusai.api.error_handlers import register_exception_handlers
from nexusai.api.main import create_app
from nexusai.core.config import Settings, get_settings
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

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_application(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    logger = logging.getLogger("nexusai")

    handlers = logger.handlers[:]
    level = logger.level
    propagation = logger.propagate

    for handler in handlers:
        logger.removeHandler(handler)

    for key in tuple(os.environ):
        if key.upper().startswith("NEXUSAI_"):
            monkeypatch.delenv(key, raising=False)

    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    yield

    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    for handler in handlers:
        logger.addHandler(handler)

    logger.setLevel(level)
    logger.propagate = propagation
    get_settings.cache_clear()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def test_default_application_factory():
    app = create_app()

    assert app.title == "NexusAI"
    assert app.version == get_settings().app_version
    assert app.state.settings is get_settings()


def test_custom_application_settings():
    settings = Settings(
        app_name="NexusAI Test",
        environment="testing",
    )

    app = create_app(settings)

    assert app.state.settings is settings
    assert app.title == "NexusAI Test"

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["service"] == "NexusAI Test"


def test_health_endpoint(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"

    assert response.json() == {
        "status": "ok",
        "service": "NexusAI",
        "version": get_settings().app_version,
    }


def test_openapi_specification(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200

    spec = response.json()

    assert spec["info"]["title"] == "NexusAI"
    assert spec["info"]["version"] == get_settings().app_version
    assert "/health" in spec["paths"]
    assert "get" in spec["paths"]["/health"]
    assert "HealthResponse" in spec["components"]["schemas"]


def test_swagger_documentation(client):
    response = client.get("/docs")

    assert response.status_code == 200
    assert "Swagger UI" in response.text


def test_unknown_endpoint(client):
    response = client.get("/unknown-endpoint")

    assert response.status_code == 404
    assert response.json() == {
        "code": "http_404",
        "message": "Not Found",
    }


def test_unsupported_http_method(client):
    response = client.post("/health")

    assert response.status_code == 405
    assert "GET" in response.headers["allow"]

    assert response.json() == {
        "code": "http_405",
        "message": "Method Not Allowed",
    }


@pytest.mark.parametrize(
    ("environment", "debug", "expected"),
    [
        ("development", True, True),
        ("development", False, False),
        ("testing", True, True),
        ("production", True, False),
        ("production", False, False),
    ],
)
def test_debug_configuration(environment, debug, expected):
    settings = Settings(
        environment=environment,
        debug=debug,
    )

    app = create_app(settings)

    assert app.debug is expected


def test_application_lifecycle(capsys):
    settings = Settings(log_level="INFO")

    with TestClient(create_app(settings)):
        startup = capsys.readouterr().err

        assert "NexusAI" in startup
        assert "starting" in startup

    shutdown = capsys.readouterr().err

    assert "NexusAI shutting down" in shutdown


class SpecialisedInvalidInputError(InvalidInputError):
    """Verify that inherited exceptions use their parent mapping."""


@pytest.mark.parametrize(
    ("error_type", "expected_status"),
    [
        (InvalidInputError, 400),
        (DocumentNotFoundError, 404),
        (UnsupportedDocumentError, 415),
        (DocumentProcessingError, 422),
        (ModelUnavailableError, 503),
        (StorageError, 500),
        (RetrievalError, 500),
        (ConfigurationError, 500),
        (NexusAIError, 500),
        (SpecialisedInvalidInputError, 400),
    ],
)
def test_application_error_handling(
    error_type,
    expected_status,
    capsys,
):
    """Verify HTTP translation, response safety and logging."""

    diagnostic = "PRIVATE_INTERNAL_DIAGNOSTIC"

    app = create_app(
        Settings(
            environment="testing",
            log_level="INFO",
        )
    )

    @app.get("/__test__/error")
    async def raise_test_error() -> None:
        raise error_type(diagnostic)

    with TestClient(app) as test_client:
        response = test_client.get("/__test__/error")

    assert response.status_code == expected_status

    assert response.headers["content-type"] == "application/json"

    assert response.json() == {
        "code": error_type.code,
        "message": error_type.public_message,
    }

    assert diagnostic not in response.text

    logs = capsys.readouterr().err

    expected_level = "ERROR" if expected_status >= 500 else "WARNING"

    assert f" | {expected_level} | " in logs
    assert f"code={error_type.code}" in logs
    assert f"status={expected_status}" in logs
    assert diagnostic not in logs


@pytest.mark.parametrize(
    ("status_code", "message", "headers"),
    [
        (401, "Unauthorized", {"WWW-Authenticate": "Bearer"}),
        (503, "Service Unavailable", {"Retry-After": "60"}),
        (499, "HTTP request failed.", {}),
        (599, "HTTP request failed.", {}),
    ],
)
def test_framework_http_error(status_code, message, headers):
    app = create_app()

    @app.get("/__test__/http-error")
    async def raise_http_error() -> None:
        raise HTTPException(
            status_code=status_code,
            detail="PRIVATE_INTERNAL_DIAGNOSTIC",
            headers=headers,
        )

    with TestClient(app) as client:
        response = client.get("/__test__/http-error")

    assert response.status_code == status_code

    assert response.json() == {
        "code": f"http_{status_code}",
        "message": message,
    }

    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in response.text

    for key, value in headers.items():
        assert response.headers[key] == value


@pytest.mark.parametrize("status_code", [204, 205, 304])
def test_http_response_without_body(status_code):
    app = create_app()

    @app.get("/__test__/empty-response")
    async def empty_response() -> None:
        raise HTTPException(
            status_code=status_code,
            detail="No response body allowed",
        )

    with TestClient(app) as client:
        response = client.get("/__test__/empty-response")

    assert response.status_code == status_code
    assert response.content == b""


@pytest.mark.parametrize(
    "request_path",
    [
        "/__test__/validate/PRIVATE_INTERNAL_DIAGNOSTIC?limit=1",
        "/__test__/validate/1?limit=PRIVATE_INTERNAL_DIAGNOSTIC",
        "/__test__/validate/1",
    ],
)
def test_request_parameter_validation(request_path):
    app = create_app()

    @app.get("/__test__/validate/{item_id}")
    async def validate(item_id: int, limit: int) -> dict[str, int]:
        return {"item_id": item_id, "limit": limit}

    with TestClient(app) as client:
        response = client.get(request_path)

    assert response.status_code == 422

    assert response.json() == {
        "code": "validation_error",
        "message": "The request failed validation.",
    }

    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in response.text


class ValidationPayload(BaseModel):
    count: int


@pytest.mark.parametrize(
    "body",
    [
        '{"count": "PRIVATE_INTERNAL_DIAGNOSTIC"}',
        "{",
    ],
)
def test_request_body_validation(body):
    app = create_app()

    @app.post("/__test__/validate-body")
    async def validate_body(
        payload: ValidationPayload,
    ) -> ValidationPayload:
        return payload

    with TestClient(app) as client:
        response = client.post(
            "/__test__/validate-body",
            content=body,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 422

    assert response.json() == {
        "code": "validation_error",
        "message": "The request failed validation.",
    }

    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in response.text


def test_unexpected_production_error(capsys):
    settings = Settings(
        environment="production",
        deployment_origin="https://nexus.example",
        deployment_token=SecretStr("A" * 43),
        debug=True,
        log_level="INFO",
    )

    app = create_app(settings)

    @app.get("/__test__/unexpected-error")
    async def raise_unexpected_error() -> None:
        raise RuntimeError("PRIVATE_INTERNAL_DIAGNOSTIC")

    assert app.debug is False

    with TestClient(
        app,
        raise_server_exceptions=False,
        base_url="https://nexus.example",
    ) as client:
        response = client.get("/__test__/unexpected-error", auth=("nexus", "A" * 43))

    assert response.status_code == 500

    assert response.json() == {
        "code": "internal_server_error",
        "message": "An unexpected application error occurred.",
    }

    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in response.text
    assert "Traceback" not in response.text

    logs = capsys.readouterr().err

    assert "Unexpected application error" in logs
    assert "RuntimeError" in logs
    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in logs


def assert_trace_headers(response) -> str:
    request_id = response.headers["x-request-id"]

    parsed = UUID(request_id)

    assert parsed.version == 4
    assert parsed.hex == request_id

    elapsed = float(response.headers["x-response-time-ms"])

    assert 0 <= elapsed < float("inf")

    return request_id


def test_request_trace_headers(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert_trace_headers(response)


def test_request_ids_are_unique(client):
    identifiers = {assert_trace_headers(client.get("/health")) for _ in range(5)}

    assert len(identifiers) == 5


def test_client_request_id_is_ignored(client):
    supplied_id = "UNTRUSTED_CLIENT_VALUE"

    response = client.get(
        "/health",
        headers={"X-Request-ID": supplied_id},
    )

    assert assert_trace_headers(response) != supplied_id


def test_request_state_matches_response_header():
    app = create_app()

    @app.get("/__test__/request-state")
    async def request_state(request: Request) -> dict[str, str]:
        return {"request_id": request.state.request_id}

    with TestClient(app) as client:
        response = client.get("/__test__/request-state")

    assert response.json()["request_id"] == assert_trace_headers(response)


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/unknown-endpoint", 404),
        ("POST", "/health", 405),
    ],
)
def test_trace_on_framework_errors(client, method, path, status):
    response = client.request(method, path)

    assert response.status_code == status
    assert_trace_headers(response)


def test_trace_on_validation_error(capsys):
    app = create_app()

    @app.get("/__test__/trace-validation")
    async def validate(count: int) -> dict[str, int]:
        return {"count": count}

    with TestClient(app) as client:
        response = client.get("/__test__/trace-validation?count=invalid")

    assert response.status_code == 422

    request_id = assert_trace_headers(response)

    logs = capsys.readouterr().err

    assert "Request validation failed" in logs
    assert f"request_id={request_id}" in logs


def test_trace_on_application_error(capsys):
    app = create_app()

    @app.get("/__test__/trace-application-error")
    async def raise_error() -> None:
        raise ModelUnavailableError("PRIVATE_DIAGNOSTIC")

    with TestClient(app) as client:
        response = client.get("/__test__/trace-application-error")

    assert response.status_code == 503

    request_id = assert_trace_headers(response)
    logs = capsys.readouterr().err

    assert "code=model_unavailable" in logs
    assert f"request_id={request_id}" in logs
    assert "PRIVATE_DIAGNOSTIC" not in logs


def test_trace_on_unexpected_error(capsys):
    app = create_app(
        Settings(
            environment="production",
            deployment_origin="https://nexus.example",
            deployment_token=SecretStr("A" * 43),
            debug=True,
        )
    )

    @app.get("/__test__/trace-unexpected-error")
    async def raise_error() -> None:
        raise RuntimeError("PRIVATE_DIAGNOSTIC")

    with TestClient(
        app,
        raise_server_exceptions=False,
        base_url="https://nexus.example",
    ) as client:
        response = client.get(
            "/__test__/trace-unexpected-error", auth=("nexus", "A" * 43)
        )

    assert response.status_code == 500

    request_id = assert_trace_headers(response)
    logs = capsys.readouterr().err

    assert "Unexpected application error" in logs
    assert f"request_id={request_id}" in logs
    assert "PRIVATE_DIAGNOSTIC" not in response.text


def test_sensitive_request_data_not_logged(capsys):
    app = create_app()

    @app.post("/__test__/private/{document_id}")
    async def process_document(
        document_id: str,
        request: Request,
    ) -> dict[str, str]:
        await request.body()
        return {"status": "ok"}

    with TestClient(app) as client:
        response = client.post(
            "/__test__/private/PRIVATE_PATH?value=PRIVATE_QUERY",
            json={"text": "PRIVATE_BODY"},
            headers={
                "Authorization": "Bearer PRIVATE_AUTH",
                "Cookie": "session=PRIVATE_COOKIE",
                "X-Request-ID": "PRIVATE_CLIENT_ID",
            },
        )

    assert response.status_code == 200

    request_id = assert_trace_headers(response)
    logs = capsys.readouterr().err

    assert f"request_id={request_id}" in logs
    assert "route=/__test__/private/{document_id}" in logs

    for sensitive_value in (
        "PRIVATE_PATH",
        "PRIVATE_QUERY",
        "PRIVATE_BODY",
        "PRIVATE_AUTH",
        "PRIVATE_COOKIE",
        "PRIVATE_CLIENT_ID",
    ):
        assert sensitive_value not in logs


def test_streaming_response_preserves_content():
    app = create_app()

    @app.get("/__test__/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b"part-one"
            yield b"part-two"

        return StreamingResponse(
            chunks(),
            media_type="text/plain",
        )

    with TestClient(app) as client:
        with client.stream("GET", "/__test__/stream") as response:
            assert response.status_code == 200
            assert_trace_headers(response)
            assert response.read() == b"part-onepart-two"


def test_error_handler_without_tracing_middleware():
    app = FastAPI()

    register_exception_handlers(app)

    @app.get("/__test__/standalone-error")
    async def raise_error() -> None:
        raise RuntimeError("PRIVATE_DIAGNOSTIC")

    with TestClient(
        app,
        raise_server_exceptions=False,
    ) as client:
        response = client.get("/__test__/standalone-error")

    assert response.status_code == 500
    assert response.json()["code"] == "internal_server_error"
    assert "x-request-id" not in response.headers
