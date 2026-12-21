"""Integration tests for the NexusAI API foundation."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nexusai.api.main import create_app
from nexusai.core.config import Settings, get_settings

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
    assert client.get("/unknown-endpoint").status_code == 404


def test_unsupported_http_method(client):
    assert client.post("/health").status_code == 405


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
