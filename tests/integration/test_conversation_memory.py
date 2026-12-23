"""Cloud conversation context and local capability isolation."""

import json
from typing import NoReturn
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from nexusai.api import cloud_chat
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def unavailable_local_engine() -> NoReturn:
    raise AssertionError("Cloud conversation must not initialise local models.")


def test_cloud_conversation_memory(monkeypatch, tmp_path):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        part = {"type": "output_text", "text": "Remembered assistant reply."}
        if payload.get("tools"):
            part["annotations"] = [
                {
                    "type": "url_citation",
                    "url": "https://example.org",
                    "title": "Example",
                }
            ]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": [{"type": "message", "content": [part]}],
                "usage": {"input_tokens": 15, "output_tokens": 20},
            },
        )

    def model_factory(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key", transport=httpx.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(cloud_chat, "OpenAIResponsesModel", model_factory)

    settings = Settings(
        environment="testing",
        data_dir=tmp_path,
        cloud_enabled=True,
        web_search_enabled=True,
    )

    def app():
        return create_app(settings, rag_factory=unavailable_local_engine)

    owner = {"X-NexusAI-Memory": str(uuid4())}
    stranger = {"X-NexusAI-Memory": str(uuid4())}
    with TestClient(app()) as client:
        assert client.get("/api/v1/conversations").status_code == 403
        created = client.post(
            "/api/v1/conversations", headers=owner, json={"title": "Test chat"}
        )
        assert created.status_code == 201
        identifier = created.json()["id"]
        private = "My private project codename is TestProjectAlpha."
        first = client.post(
            "/api/v1/chat",
            headers=owner,
            json={"question": private, "conversation_id": identifier},
        )
        assert first.status_code == 200
        assert (
            client.get(
                "/api/v1/conversations/" + identifier, headers=stranger
            ).status_code
            == 404
        )

    with TestClient(app()) as client:
        detail = client.get("/api/v1/conversations/" + identifier, headers=owner)
        assert detail.json()["turns"][0]["question"] == private
        assert detail.headers["Cache-Control"] == "no-store"

        second = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "What is my project called?",
                "conversation_id": identifier,
            },
        )
        assert second.status_code == 200
        history = json.loads(requests[-1]["input"])["conversation_history"]
        assert history[0]["question"] == private
        assert history[0]["answer"] == "Remembered assistant reply."

        web = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "Find AI research.",
                "conversation_id": identifier,
                "auto_search": True,
            },
        )
        assert web.status_code == 200
        assert requests[-1]["input"] == "Find AI research."

        following = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "Continue our private chat.",
                "conversation_id": identifier,
            },
        )
        assert following.status_code == 200
        history = json.loads(requests[-1]["input"])["conversation_history"]
        assert all(item["question"] != "Find AI research." for item in history)

        assert (
            client.patch(
                "/api/v1/conversations/" + identifier,
                headers=owner,
                json={"title": "Renamed"},
            ).status_code
            == 200
        )
        assert (
            client.get("/api/v1/conversations", headers=owner).json()[0]["title"]
            == "Renamed"
        )

        assert (
            client.delete(
                "/api/v1/conversations/" + identifier, headers=stranger
            ).status_code
            == 404
        )
        assert (
            client.delete(
                "/api/v1/conversations/" + identifier, headers=owner
            ).status_code
            == 200
        )
        assert client.get("/api/v1/conversations", headers=owner).json() == []
