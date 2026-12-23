"""Image intelligence API tests using an offline Responses API transport."""

import json
from base64 import b64decode, b64encode
from struct import pack
from zlib import compress, crc32

import httpx
import pytest
from fastapi.testclient import TestClient

from nexusai.api.main import create_app
from nexusai.api.routes import vision
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel

pytestmark = pytest.mark.integration


def png_chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))


def png_bytes(*, metadata=False):
    content = b"\x89PNG\r\n\x1a\n"
    content += png_chunk(b"IHDR", pack(">IIBBBBB", 20, 12, 8, 2, 0, 0, 0))
    if metadata:
        content += png_chunk(b"tEXt", b"private\0not for provider")
    content += png_chunk(b"IDAT", compress((b"\x00" + b"\x00\xff\x00" * 20) * 12))
    return content + png_chunk(b"IEND", b"")


def image_payload():
    return {
        "question": "What colour is shown?",
        "media_type": "image/png",
        "image_base64": b64encode(png_bytes(metadata=True)).decode("ascii"),
    }


def make_app(tmp_path, *, cloud_enabled=True):
    def no_local_model():
        raise AssertionError("Vision must not initialise local retrieval.")

    return create_app(
        Settings(
            environment="testing",
            cloud_enabled=cloud_enabled,
            data_dir=tmp_path,
        ),
        rag_factory=no_local_model,
    )


def test_vision_cloud_request(tmp_path, monkeypatch):
    calls = []

    def receive(request):
        data = json.loads(request.content)
        calls.append(data)
        assert data["store"] is False
        assert "tools" not in data
        assert "tool_choice" not in data
        assert "untrusted evidence" in data["instructions"]
        content = data["input"][0]["content"]
        assert content[0] == {
            "type": "input_text",
            "text": "What colour is shown?",
        }
        assert content[1]["type"] == "input_image"
        encoded = content[1]["image_url"]
        assert encoded.startswith("data:image/png;base64,")
        assert b64decode(encoded.split(",", 1)[1]) == png_bytes()
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": "A green rectangle."}
                        ],
                    }
                ],
                "usage": {"input_tokens": 30, "output_tokens": 5},
            },
        )

    monkeypatch.setattr(
        vision,
        "OpenAIResponsesModel",
        lambda **kwargs: OpenAIResponsesModel(
            **kwargs, api_key="offline-test", transport=httpx.MockTransport(receive)
        ),
    )
    client = TestClient(make_app(tmp_path))
    response = client.post("/api/v1/vision", json=image_payload())
    assert response.status_code == 200
    result = response.json()
    assert result["answer"] == "A green rectangle."
    assert result["image_width"] == 20
    assert result["image_height"] == 12
    assert result["media_type"] == "image/png"
    assert result["generation"]["input_tokens"] == 30
    assert result["generation"]["model_key"] == "gpt-6.2-sol"
    assert response.headers["cache-control"] == "no-store"
    assert len(calls) == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({}, 400),
        (
            {"question": "describe", "media_type": "image/png", "image_base64": "!!!!"},
            400,
        ),
        (
            {"question": "describe", "media_type": "image/gif", "image_base64": "YWJj"},
            400,
        ),
    ],
)
def test_vision_invalid_request_no_provider(tmp_path, monkeypatch, payload, status):
    def no_provider(**kwargs):
        raise AssertionError("Invalid uploads must not call the provider.")

    monkeypatch.setattr(vision, "OpenAIResponsesModel", no_provider)
    response = TestClient(make_app(tmp_path)).post("/api/v1/vision", json=payload)
    assert response.status_code == status


def test_vision_disabled(tmp_path):
    response = TestClient(make_app(tmp_path, cloud_enabled=False)).post(
        "/api/v1/vision", json=image_payload()
    )
    assert response.status_code == 503


def test_vision_rejects_cross_origin(tmp_path):
    response = TestClient(make_app(tmp_path)).post(
        "/api/v1/vision",
        json=image_payload(),
        headers={"Origin": "https://example.org"},
    )
    assert response.status_code == 403


def test_vision_requires_json(tmp_path):
    response = TestClient(make_app(tmp_path)).post(
        "/api/v1/vision", content="not JSON", headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 415


def test_vision_body_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(vision, "MAX_VISION_BODY_BYTES", 20)
    response = TestClient(make_app(tmp_path)).post(
        "/api/v1/vision", json=image_payload()
    )
    assert response.status_code == 413


def test_vision_provider_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        vision,
        "OpenAIResponsesModel",
        lambda **kwargs: OpenAIResponsesModel(
            **kwargs,
            api_key="offline-test",
            transport=httpx.MockTransport(lambda request: httpx.Response(429)),
        ),
    )
    response = TestClient(make_app(tmp_path)).post(
        "/api/v1/vision", json=image_payload()
    )
    assert response.status_code == 503


@pytest.mark.parametrize(
    ("model", "tool_call"),
    [("unexpected-model", False), ("gpt-6.2-sol", True)],
)
def test_vision_rejects_unexpected_provider_response(
    tmp_path, monkeypatch, model, tool_call
):
    def receive(request):
        output = [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "Answer"}],
            }
        ]
        if tool_call:
            output.insert(0, {"type": "web_search_call"})
        return httpx.Response(
            200, json={"status": "completed", "model": model, "output": output}
        )

    monkeypatch.setattr(
        vision,
        "OpenAIResponsesModel",
        lambda **kwargs: OpenAIResponsesModel(
            **kwargs, api_key="offline-test", transport=httpx.MockTransport(receive)
        ),
    )
    assert (
        TestClient(make_app(tmp_path))
        .post("/api/v1/vision", json=image_payload())
        .status_code
        == 503
    )
