"""Cloud conversation context and local capability isolation."""

import json
from typing import NoReturn
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from nexusai.api import cloud_chat
from nexusai.api.conversation_memory import conversation_context
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel
from nexusai.infrastructure.repositories.conversation_store import (
    Conversation,
    ConversationSummary,
    StoredTurn,
)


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
        result = {
            "status": "completed",
            "model": "gpt-6.2-sol",
            "output": [{"type": "message", "content": [part]}],
            "usage": {"input_tokens": 15, "output_tokens": 20},
        }
        if payload.get("stream"):
            frames = [
                {"type": "response.output_text.delta", "delta": part["text"]},
                {"type": "response.completed", "response": result},
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames),
            )
        return httpx.Response(200, json=result)

    def model_factory(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
            async_transport=httpx.MockTransport(handler),
            **kwargs,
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
        assert any(item["question"] == "Find AI research." for item in history)
        assert any(item["question"] == private for item in history)

        # A new explicit web request can see the earlier automatic web turn,
        # but must not transmit general-only chat or the browser's previous question.
        web_followup = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "Explain the second development.",
                "mode": "web",
                "previous_question": "PRIVATE_BROWSER_CONTEXT",
                "conversation_id": identifier,
            },
        )
        assert web_followup.status_code == 200
        prompt = json.loads(requests[-1]["input"])
        assert prompt["question"] == "Explain the second development."
        assert prompt["previous_question"] is None
        assert prompt["conversation_history"] == [
            {
                "question": "Find AI research.",
                "answer": web.json()["answer"],
            }
        ]
        assert private not in requests[-1]["input"]
        assert "PRIVATE_BROWSER_CONTEXT" not in requests[-1]["input"]

        # Automatic follow-ups also see prior explicitly web-enabled turns.
        auto_followup = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "Give more detail.",
                "auto_search": True,
                "conversation_id": identifier,
            },
        )
        assert auto_followup.status_code == 200
        history = json.loads(requests[-1]["input"])["conversation_history"]
        assert [item["question"] for item in history] == [
            "Find AI research.",
            "Explain the second development.",
        ]

        # The browser uses streaming for general mode.
        streamed = client.post(
            "/api/v1/chat/stream",
            headers=owner,
            json={
                "question": "Explain the second development again.",
                "conversation_id": identifier,
            },
        )
        assert streamed.status_code == 200
        assert "event: result" in streamed.text
        assert "event: error" not in streamed.text
        assert requests[-1]["stream"] is True
        assert "tools" not in requests[-1]
        history = json.loads(requests[-1]["input"])["conversation_history"]
        assert any(item["question"] == "Find AI research." for item in history)

        # Cloud memory is scoped to a single conversation, even for one account.
        other = client.post(
            "/api/v1/conversations", headers=owner, json={"title": "Other"}
        ).json()["id"]
        isolated = client.post(
            "/api/v1/chat",
            headers=owner,
            json={
                "question": "What was the second development?",
                "mode": "web",
                "conversation_id": other,
            },
        )
        assert isolated.status_code == 200
        assert requests[-1]["input"] == "What was the second development?"
        assert (
            client.delete("/api/v1/conversations/" + other, headers=owner).status_code
            == 200
        )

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


def test_context_excludes_private_and_legacy_turns():
    response = {
        "mode": "general",
        "status": "answered",
        "answered": True,
        "answer": "Stored reply.",
        "citations": [],
        "citation_count": 0,
        "web_results": [],
        "generation": None,
        "retrieval_ms": 0,
        "elapsed_ms": 0,
    }

    def turn(question, mode, eligible=True, document_id=None, **overrides):
        return StoredTurn(
            question=question,
            mode=mode,
            document_id=document_id,
            response_json=json.dumps(response | overrides),
            cloud_context=eligible,
        )

    conversation = Conversation(
        summary=ConversationSummary("id", "Test", "now", 7),
        turns=(
            turn("GENERAL_ONLY", "general"),
            turn("WEB_ALLOWED", "web"),
            turn("LEGACY_WEB", "auto", eligible=False),
            turn("PRIVATE_DOCUMENT", "documents"),
            turn("PRIVATE_RESEARCH", "research_library"),
            turn("PRIVATE_ID", "web", document_id="document-id"),
            turn("FAILED_WEB", "web", answered=False),
        ),
    )
    assert [item["question"] for item in conversation_context(conversation)] == [
        "GENERAL_ONLY",
        "WEB_ALLOWED",
    ]
    assert [
        item["question"] for item in conversation_context(conversation, web_only=True)
    ] == ["WEB_ALLOWED"]

    # Keep a longer recent report while retaining the overall context bound.
    long_report = turn("Latest developments", "web", answer="a" * 7000)
    older = turn("Earlier", "web", answer="b" * 4000)
    bounded = Conversation(
        summary=ConversationSummary("id", "Test", "now", 2),
        turns=(older, long_report),
    )
    context = conversation_context(bounded, web_only=True)
    assert context[-1]["answer"] == "a" * 4500
    assert sum(len(item["question"]) + len(item["answer"]) for item in context) <= 6000
