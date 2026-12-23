"""Real authenticated API and accounting, using a simulated provider transport."""

import json
from base64 import b64encode
from pathlib import Path
from struct import pack
from zlib import compress, crc32

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import cloud_chat, research
from nexusai.api.main import create_app
from nexusai.api.routes import vision
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
HEADERS = {"Origin": ORIGIN}
WORKSPACE = "X-NexusAI-Workspace"


def config(tmp_path: Path, **overrides):
    return Settings(
        **{
            "environment": "production",
            "data_dir": tmp_path,
            "deployment_origin": ORIGIN,
            "deployment_token": SecretStr(AUTH[1]),
            "deployment_requests_per_minute": 120,
            "private_accounts_enabled": True,
            "tenant_workspaces_enabled": True,
            "usage_limits_enabled": True,
            "cloud_enabled": True,
            "web_search_enabled": True,
            "usage_input_reservation_tokens": 1024,
            "usage_input_rate_microusd": 1_000_000,
            "usage_output_rate_microusd": 2_000_000,
            "usage_web_rate_microusd": 10_000,
            **overrides,
        }
    )


def login(client, email, *, register=True):
    client.auth = AUTH
    credentials = {"email": email, "password": "private testing password"}
    if register:
        assert (
            client.post(
                "/api/v1/accounts/register", json=credentials, headers=HEADERS
            ).status_code
            == 201
        )
    response = client.post("/api/v1/accounts/login", json=credentials, headers=HEADERS)
    assert response.status_code == 200, response.text
    identifier = response.json()["id"]
    client.headers[WORKSPACE] = identifier
    return identifier


def provider(monkeypatch):
    calls = []
    mode = {"fail": False}

    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        if mode["fail"]:
            return httpx.Response(503, json={})
        searching = bool(payload.get("tools"))
        synthesis = "research synthesizer" in payload.get("instructions", "")
        content = {
            "type": "output_text",
            "text": "Research claim."
            if searching
            else ("Research claim [W1]." if synthesis else "Hello."),
            "annotations": [
                {
                    "type": "url_citation",
                    "title": "Research",
                    "url": "https://example.org/source",
                }
            ]
            if searching
            else [],
        }
        output = [{"type": "web_search_call"}] if searching else []
        output.append({"type": "message", "content": [content]})
        data = {
            "status": "completed",
            "model": "gpt-6.2-sol",
            "output": output,
            "usage": {"input_tokens": 10, "output_tokens": 20},
        }
        if payload.get("stream"):
            frames = [
                {"type": "response.output_text.delta", "delta": "Hello."},
                {"type": "response.completed", "response": data},
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames),
            )
        return httpx.Response(200, json=data)

    def factory(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
            async_transport=httpx.MockTransport(handler),
            **kwargs,
        )

    for module in (cloud_chat, research, vision):
        monkeypatch.setattr(module, "OpenAIResponsesModel", factory)
    return calls, mode


def test_streaming_multi_pass_research_and_account_isolation(tmp_path, monkeypatch):
    calls, _ = provider(monkeypatch)
    app = create_app(
        config(tmp_path, usage_cloud_calls_per_day=6, usage_research_per_day=1)
    )
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        assert a.get("/api/v1/usage", auth=AUTH).status_code == 401
        aid = login(a, "a@example.test")
        bid = login(b, "b@example.test")
        assert aid != bid
        assert a.get("/api/v1/usage", headers={WORKSPACE: bid}).status_code == 409
        assert a.get("/api/v1/usage").json()["monthly"]["cloud_calls"] == 0
        assert 'id="usage-panel"' in a.get("/").text

        path = "/api/v1/chat"
        general = {"question": "Hello", "mode": "general"}
        response = a.post(path, json=general, headers=HEADERS)
        assert response.status_code == 200, response.text
        response = a.post(path + "/stream", json=general, headers=HEADERS)
        assert "event: result" in response.text
        response = a.post(path, json={**general, "mode": "web"}, headers=HEADERS)
        assert response.status_code == 200, response.text
        response = a.post(path, json={**general, "mode": "research"}, headers=HEADERS)
        assert response.status_code == 200, response.text
        assert len(calls) == 6
        usage = a.get("/api/v1/usage").json()
        assert usage["daily"]["requests"] == 4
        assert usage["daily"]["deep_research"] == 1
        assert usage["monthly"]["cloud_calls"] == 6
        assert usage["monthly"]["input_tokens"] == 60
        assert usage["monthly"]["output_tokens"] == 120
        assert usage["monthly"]["web_calls"] == 3
        assert usage["monthly"]["estimated_microusd"] == 30_300
        assert usage["monthly"]["uncertain_calls"] == 0

        for payload in (general, {**general, "mode": "research"}):
            denied = a.post(path, json=payload, headers=HEADERS)
            assert denied.status_code == 429, denied.text
            assert denied.json()["code"] == "usage_limit"
        assert len(calls) == 6
        stream = a.post(path + "/stream", json=general, headers=HEADERS)
        assert "event: error" in stream.text and "usage_limit" in stream.text
        assert len(calls) == 6
        assert b.get("/api/v1/usage").json()["monthly"]["cloud_calls"] == 0
        assert b.post(path, json=general, headers=HEADERS).status_code == 200
        assert len(calls) == 7

    # New app and SQLite connections, same durable account budget.
    with TestClient(
        create_app(config(tmp_path, usage_cloud_calls_per_day=6)), base_url=ORIGIN
    ) as restarted:
        login(restarted, "a@example.test", register=False)
        assert restarted.get("/api/v1/usage").json()["monthly"]["cloud_calls"] == 6
        assert restarted.post(path, json=general, headers=HEADERS).status_code == 429
        assert len(calls) == 7


def test_failed_provider_attempt_retained_and_global_limit(tmp_path, monkeypatch):
    calls, mode = provider(monkeypatch)
    mode["fail"] = True
    app = create_app(config(tmp_path, usage_global_budget_microusd=9024))
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        login(a, "a@example.test")
        login(b, "b@example.test")
        payload = {"question": "Hello"}
        denied = a.post("/api/v1/chat", json=payload, headers=HEADERS)
        assert denied.status_code == 503
        assert len(calls) == 1
        usage = a.get("/api/v1/usage").json()["monthly"]
        assert usage["cloud_calls"] == usage["uncertain_calls"] == 1
        assert usage["estimated_microusd"] == 9024
        mode["fail"] = False
        denied = b.post("/api/v1/chat", json=payload, headers=HEADERS)
        assert denied.status_code == 429
        assert len(calls) == 1
        assert b.get("/api/v1/usage").json()["monthly"]["cloud_calls"] == 0


def test_request_quota_rejects_before_provider_and_legacy_is_unchanged(
    tmp_path, monkeypatch
):
    calls, _ = provider(monkeypatch)
    app = create_app(config(tmp_path, usage_requests_per_day=1))
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, "a@example.test")
        assert (
            client.post(
                "/api/v1/chat", headers=HEADERS, json={"question": "Hello"}
            ).status_code
            == 200
        )
        denied = client.post(
            "/api/v1/chat", headers=HEADERS, json={"question": "Hello"}
        )
        assert denied.status_code == 429
        assert len(calls) == 1
        assert client.get("/api/v1/usage").json()["daily"]["requests"] == 1

    with TestClient(
        create_app(
            Settings(environment="testing", data_dir=tmp_path, cloud_enabled=True)
        )
    ) as client:
        assert client.get("/api/v1/usage").json() == {"enabled": False}
        assert (
            client.post("/api/v1/chat", json={"question": "Hello"}).status_code == 200
        )
        assert len(calls) == 2


def test_vision_reserves_cloud_allowance_and_denies_next_call(tmp_path, monkeypatch):
    calls, _ = provider(monkeypatch)

    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )
    payload = {
        "question": "Describe this image.",
        "media_type": "image/png",
        "image_base64": b64encode(png).decode("ascii"),
    }
    app = create_app(config(tmp_path, usage_cloud_calls_per_day=1))
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, "a@example.test")
        result = client.post("/api/v1/vision", json=payload, headers=HEADERS)
        assert result.status_code == 200, result.text
        assert len(calls) == 1
        assert calls[0]["input"][0]["content"][1]["type"] == "input_image"
        usage = client.get("/api/v1/usage").json()["monthly"]
        assert usage["cloud_calls"] == 1
        assert usage["accounted_tokens"] == 30
        assert (
            client.post("/api/v1/vision", json=payload, headers=HEADERS).status_code
            == 429
        )
        assert len(calls) == 1


def test_ledger_failure_prevents_paid_dispatch(tmp_path, monkeypatch):
    calls, _ = provider(monkeypatch)
    # Prevent the ledger directory from being created.
    (tmp_path / "usage").write_text("not a directory")
    app = create_app(config(tmp_path))
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, "a@example.test")
        result = client.post(
            "/api/v1/chat", json={"question": "Hello"}, headers=HEADERS
        )
        assert result.status_code == 503
        assert result.json()["code"] == "usage_unavailable"
        assert client.get("/api/v1/usage").status_code == 503
        assert not calls
