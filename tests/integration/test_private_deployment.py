"""Production owner boundary tests without cloud or local model calls."""

from pathlib import Path
from typing import NoReturn
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api.main import create_app
from nexusai.core.config import Settings

ORIGIN = "https://nexus.example"
TOKEN = "A" * 43
AUTH = ("nexus", TOKEN)


def unavailable_engine() -> NoReturn:
    raise AssertionError("The access boundary must not initialise the AI engine.")


def pilot(tmp_path: Path, **overrides) -> TestClient:
    settings = {
        "environment": "production",
        "data_dir": tmp_path,
        "deployment_origin": ORIGIN,
        "deployment_token": SecretStr(TOKEN),
        **overrides,
    }
    return TestClient(
        create_app(Settings(**settings), rag_factory=unavailable_engine),
        base_url=ORIGIN,
    )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/"),
        ("GET", "/health"),
        ("GET", "/workspace.js"),
        ("GET", "/markdown.js"),
        ("GET", "/answer-content.js"),
        ("GET", "/answer-pdf.js"),
        ("GET", "/answer-office.js"),
        ("GET", "/chat-stream.js"),
        ("GET", "/api/v1/documents"),
        ("GET", "/api/v1/conversations"),
        ("GET", "/openapi.json"),
        ("POST", "/api/v1/documents"),
        ("POST", "/api/v1/ask"),
        ("POST", "/api/v1/ask/stream"),
        ("POST", "/api/v1/search"),
        ("POST", "/api/v1/chat"),
        ("POST", "/api/v1/chat/stream"),
        ("POST", "/api/v1/vision"),
        ("DELETE", "/api/v1/research-library"),
    ],
)
def test_production_routes_require_owner(tmp_path, method, path):
    with pilot(tmp_path) as client:
        response = client.request(method, path, headers={"Origin": ORIGIN})
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic ")
        assert response.headers["cache-control"] == "no-store"


def test_authenticated_health_and_hidden_schema(tmp_path):
    with pilot(tmp_path) as client:
        assert client.get("/health", auth=("nexus", "wrong")).status_code == 401
        response = client.get("/health", auth=AUTH)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["strict-transport-security"] == "max-age=31536000"
        assert response.headers["x-frame-options"] == "DENY"
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path, auth=AUTH).status_code == 404


def test_origin_and_secure_transport(tmp_path):
    with pilot(tmp_path) as client:
        assert client.get("http://nexus.example/health", auth=AUTH).status_code == 403
        assert (
            client.get(
                "/health", auth=AUTH, headers={"Host": "elsewhere.example"}
            ).status_code
            == 403
        )
        for headers in (
            {},
            {"Origin": "https://elsewhere.example"},
            {"Origin": "null"},
            {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"},
            {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"},
        ):
            response = client.post("/api/v1/chat", auth=AUTH, headers=headers, json={})
            assert response.status_code == 403
        assert (
            client.get(
                "/health", auth=AUTH, headers={"Origin": "https://elsewhere.example"}
            ).status_code
            == 403
        )


def test_missing_deployment_configuration_fails_closed(tmp_path):
    with pilot(tmp_path, deployment_token=None) as client:
        assert client.get("/health", auth=AUTH).status_code == 503


def test_private_memory_and_request_budget(tmp_path):
    headers = {"Origin": ORIGIN, "X-NexusAI-Memory": str(uuid4())}
    with pilot(tmp_path, deployment_requests_per_minute=1) as client:
        response = client.post(
            "/api/v1/conversations", auth=AUTH, headers=headers, json={"title": "Pilot"}
        )
        assert response.status_code == 201, response.text
        conversation_id = response.json()["id"]
        path = "/api/v1/conversations/" + conversation_id
        response = client.get(path, auth=AUTH, headers=headers)
        assert response.status_code == 200
        assert response.json()["summary"]["title"] == "Pilot"
        other = {"X-NexusAI-Memory": str(uuid4())}
        assert client.get(path, auth=AUTH, headers=other).status_code == 404
        response = client.post(
            "/api/v1/conversations",
            auth=AUTH,
            headers=headers,
            json={"title": "Limited"},
        )
        assert response.status_code == 429
        assert 1 <= int(response.headers["retry-after"]) <= 60


def test_bounded_requests(tmp_path):
    with pilot(tmp_path) as client:
        for content in (b"x" * 65537, iter([b"x" * 32768, b"x" * 32769])):
            response = client.post(
                "/api/v1/chat", auth=AUTH, headers={"Origin": ORIGIN}, content=content
            )
            assert response.status_code == 413
        response = client.post(
            "/api/v1/chat", auth=AUTH, headers={"Origin": ORIGIN}, json={}
        )
        assert response.status_code == 422


def test_private_research_access(tmp_path):
    with pilot(tmp_path) as client:
        response = client.delete(
            "/api/v1/research-library",
            auth=AUTH,
            headers={"Origin": ORIGIN, "X-NexusAI-Research": str(uuid4())},
        )
        assert response.status_code == 204
        response = client.delete(
            "/api/v1/research-library", auth=AUTH, headers={"Origin": ORIGIN}
        )
        assert response.status_code == 403


def test_browser_account_origin_policy(tmp_path):
    with pilot(tmp_path, private_accounts_enabled=True) as client:
        page = client.get("/accounts", auth=AUTH)
        assert page.status_code == 200
        assert page.headers["referrer-policy"] == "same-origin"

        for headers in (
            {},
            {"Origin": "null"},
            {"Origin": "https://elsewhere.example"},
            {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"},
            {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"},
        ):
            response = client.post(
                "/api/v1/accounts/login",
                auth=AUTH,
                headers=headers,
                json={},
            )
            assert response.status_code == 403

        response = client.post(
            "/api/v1/accounts/login",
            auth=AUTH,
            headers={
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
            },
            json={},
        )
        assert response.status_code == 422
