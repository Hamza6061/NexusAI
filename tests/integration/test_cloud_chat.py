"""Cloud chatbot API integration tests using simulated cloud responses."""

import json
from pathlib import Path
from typing import NoReturn

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import cloud_chat
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def unavailable_local_engine() -> NoReturn:
    raise AssertionError("Cloud chat must not initialise the local AI engine.")


@pytest.mark.parametrize(
    ("mode", "automatic", "search_choice", "use_sources"),
    [
        ("general", False, None, False),
        ("web", False, "required", True),
        ("general", True, "auto", True),
        ("general", True, "auto", False),
    ],
)
def test_cloud_chat_routing(
    monkeypatch,
    tmp_path: Path,
    mode,
    automatic,
    search_choice,
    use_sources,
):
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)

        assert payload.get("tool_choice") == search_choice
        assert payload["store"] is False

        if search_choice:
            assert payload["max_tool_calls"] == 3
            assert "private previous question" not in payload["input"]

        annotations = []

        if use_sources:
            annotations = [
                {
                    "type": "url_citation",
                    "url": "https://example.org/research",
                    "title": "Research source",
                }
            ]

        output = []

        if use_sources:
            output.append({"type": "web_search_call"})

        output.append(
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "NexusAI cloud response.",
                        "annotations": annotations,
                    }
                ],
            }
        )

        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": output,
                "usage": {
                    "input_tokens": 15,
                    "output_tokens": 20,
                },
            },
        )

    def model_factory(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
            **kwargs,
        )

    monkeypatch.setattr(
        cloud_chat,
        "OpenAIResponsesModel",
        model_factory,
    )

    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            cloud_enabled=True,
            web_search_enabled=True,
            cloud_model="gpt-6.2-sol",
        ),
        rag_factory=unavailable_local_engine,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={
                "question": "Explain AI research.",
                "mode": mode,
                "auto_search": automatic,
                "previous_question": "private previous question",
            },
        )

    assert response.status_code == 200

    result = response.json()

    assert result["answered"] is True
    assert "NexusAI cloud response" in result["answer"]
    assert result["generation"]["model_key"] == "gpt-6.2-sol"

    if use_sources:
        assert result["mode"] == "web"
        assert result["citation_count"] == 1
        assert "[W1]" in result["answer"]
        assert result["citations"][0]["url"] == ("https://example.org/research")
    else:
        assert result["mode"] == "general"
        assert result["citation_count"] == 0


def test_automatic_search_requires_cloud(tmp_path: Path):
    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            cloud_enabled=False,
            web_search_enabled=False,
        ),
        rag_factory=unavailable_local_engine,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={
                "question": "Find recent AI news.",
                "mode": "general",
                "auto_search": True,
            },
        )

    assert response.status_code == 400


@pytest.mark.parametrize("environment", ["testing", "production"])
@pytest.mark.parametrize("completed", [True, False])
def test_live_cloud_chat_and_memory(monkeypatch, tmp_path, completed, environment):
    from uuid import uuid4

    def handler(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert "tools" not in payload
        prompt = json.loads(payload["input"])
        assert prompt["question"] == "Explain AI."
        frames = [
            {"type": "response.output_text.delta", "delta": "AI "},
            {"type": "response.output_text.delta", "delta": "means learning."},
        ]
        if completed:
            frames.append(
                {
                    "type": "response.completed",
                    "response": {
                        "status": "completed",
                        "model": "gpt-6.2-sol",
                        "output": [
                            {
                                "type": "message",
                                "content": [
                                    {
                                        "type": "output_text",
                                        "text": "AI means learning.",
                                    }
                                ],
                            }
                        ],
                    },
                }
            )
        else:
            frames.append({"type": "response.incomplete"})
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames),
        )

    def model_factory(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key", async_transport=httpx.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(cloud_chat, "OpenAIResponsesModel", model_factory)
    origin = "https://nexus.example"
    token = "A" * 43
    app = create_app(
        Settings(
            environment=environment,
            data_dir=tmp_path,
            cloud_enabled=True,
            deployment_origin=origin if environment == "production" else None,
            deployment_token=SecretStr(token) if environment == "production" else None,
        ),
        rag_factory=unavailable_local_engine,
    )
    headers = {"X-NexusAI-Memory": str(uuid4())}
    with TestClient(
        app,
        base_url=origin if environment == "production" else "http://testserver",
    ) as client:
        if environment == "production":
            client.auth = ("nexus", token)
            headers["Origin"] = origin
        assert client.get("/api/v1/chat/capabilities").json()["cloud_streaming"]
        conversation = client.post(
            "/api/v1/conversations", headers=headers, json={"title": "Live chat"}
        )
        assert conversation.status_code == 201
        identifier = conversation.json()["id"]
        response = client.post(
            "/api/v1/chat/stream",
            headers=headers,
            json={"question": "Explain AI.", "conversation_id": identifier},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert 'event: delta\ndata: {"text":"AI "}' in response.text
        assert 'event: delta\ndata: {"text":"means learning."}' in response.text
        detail = client.get("/api/v1/conversations/" + identifier, headers=headers)
        assert detail.status_code == 200
        if completed:
            assert "event: result" in response.text
            assert "event: error" not in response.text
            assert detail.json()["summary"]["revision"] == 1
            assert (
                detail.json()["turns"][0]["response"]["answer"] == "AI means learning."
            )
        else:
            assert "event: error" in response.text
            assert "event: result" not in response.text
            assert detail.json()["summary"]["revision"] == 0
            assert detail.json()["turns"] == []


def test_live_chat_disconnect_closes_upstream(monkeypatch, tmp_path):
    import asyncio

    from starlette.requests import Request
    from starlette.types import Message

    from nexusai.api.routes.assistant import stream_chat
    from nexusai.api.schemas.assistant import ChatRequest

    async def verify():
        closed = asyncio.Event()

        class ProviderStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                await asyncio.Event().wait()

            async def aclose(self):
                closed.set()

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="test-key",
                async_transport=httpx.MockTransport(
                    lambda request: httpx.Response(
                        200,
                        headers={"content-type": "text/event-stream"},
                        stream=ProviderStream(),
                    )
                ),
                **kwargs,
            )

        monkeypatch.setattr(cloud_chat, "OpenAIResponsesModel", factory)
        app = create_app(
            Settings(environment="testing", data_dir=tmp_path, cloud_enabled=True),
            rag_factory=unavailable_local_engine,
        )
        request = Request(
            {
                "type": "http",
                "scheme": "http",
                "server": ("testserver", 80),
                "path": "/api/v1/chat/stream",
                "headers": [],
                "app": app,
            }
        )
        response = await stream_chat(request, ChatRequest(question="Explain AI."))

        async def disconnect(message: Message) -> None:
            if b"event: delta" in message.get("body", b""):
                raise OSError("Client disconnected")

        with pytest.raises(OSError):
            await asyncio.wait_for(response.stream_response(disconnect), timeout=3)
        await asyncio.wait_for(closed.wait(), timeout=2)

    asyncio.run(verify())
