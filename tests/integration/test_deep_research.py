"""Offline integration verification for deep and retained research."""

import json
import logging
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from nexusai.api import research
from nexusai.api.main import create_app
from nexusai.application.services.document_embedding import DocumentEmbeddingService
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel

QUESTION = "What is retrieval augmented generation?"
PRIVATE = "Unrelated confidential previous conversation."


class TestEmbedding:
    __test__ = False
    model_key = "test-embedding@v1"
    dimension = 2

    def encode(self, texts):
        return tuple(
            (0.0, 1.0) if "unrelated" in text.lower() else (1.0, 0.0) for text in texts
        )


def unexpected_rag():
    raise AssertionError("Web research must not initialize the document engine.")


@pytest.fixture(autouse=True)
def isolated_api_logging():
    logger = logging.getLogger("nexusai")
    original_handlers = logger.handlers[:]
    original_level = logger.level
    original_propagation = logger.propagate

    for handler in original_handlers:
        logger.removeHandler(handler)
    try:
        yield
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            if handler.get_name() == "nexusai.console":
                handler.close()
        for handler in original_handlers:
            logger.addHandler(handler)
        logger.setLevel(original_level)
        logger.propagate = original_propagation


@pytest.fixture
def research_client(monkeypatch, tmp_path):
    calls = []
    synthesized = [
        "Retrieval augments generation [W1]. Independent research agrees [W2]."
    ]

    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload["store"] is False
        assert PRIVATE not in request.content.decode()
        if payload.get("tools"):
            assert payload["tool_choice"] == "required"
            assert payload["max_tool_calls"] == 3
            assert payload["input"] == QUESTION
            count = sum("tools" in call for call in calls)
            annotations = [
                {
                    "type": "url_citation",
                    "url": "https://example.org/primary",
                    "title": '<visual_element id="e1">',
                }
            ]
            if count % 2 == 0:
                annotations.append(
                    {
                        "type": "url_citation",
                        "url": "https://example.org/independent",
                        "title": "Independent research",
                    }
                )
            text = "Public research summary."
        else:
            assert "tool_choice" not in payload
            prompt = json.loads(payload["input"])
            assert len(prompt["sources"]) == 2
            assert prompt["sources"][0]["source_id"] == "W1"
            assert prompt["sources"][1]["source_id"] == "W2"
            annotations = []
            text = synthesized[0]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": text,
                                "annotations": annotations,
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 20, "output_tokens": 10},
            },
        )

    monkeypatch.setattr(
        research,
        "OpenAIResponsesModel",
        lambda **kw: OpenAIResponsesModel(
            api_key="test-key", transport=httpx.MockTransport(handler), **kw
        ),
    )
    monkeypatch.setattr(
        research,
        "research_embedding",
        lambda: DocumentEmbeddingService(TestEmbedding()),
    )
    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            cloud_enabled=True,
            web_search_enabled=True,
        ),
        rag_factory=unexpected_rag,
    )
    with TestClient(app) as client:
        yield client, calls, synthesized


def test_deep_research_and_saved_reuse(research_client):
    client, calls, _ = research_client
    headers = {"X-NexusAI-Research": str(uuid4())}
    other = {"X-NexusAI-Research": str(uuid4())}
    response = client.post(
        "/api/v1/chat",
        headers=headers,
        json={
            "mode": "research",
            "question": QUESTION,
            "previous_question": PRIVATE,
            "save_research": True,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["answered"]
    assert result["research_saved"]
    assert result["citation_count"] == 2
    assert result["citations"][0]["title"] == "example.org"
    assert all(item["retrieved_at"] for item in result["citations"])
    assert calls[0]["instructions"] != calls[1]["instructions"]
    assert len(calls) == 3
    assert result["generation"]["input_tokens"] == 60

    payload = {"mode": "research_library", "question": QUESTION}
    response = client.post("/api/v1/chat", headers=other, json=payload)
    assert response.json()["status"] == "insufficient_evidence"
    assert len(calls) == 3

    response = client.post("/api/v1/chat", headers=headers, json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["answered"]
    assert result["citation_count"] == 2
    assert "no live search" in result["answer"]
    assert len(calls) == 4
    assert "tools" not in calls[-1]

    response = client.post(
        "/api/v1/chat",
        headers=headers,
        json={**payload, "question": "Unrelated topic about cooking."},
    )
    assert not response.json()["answered"]
    assert len(calls) == 4

    assert client.delete("/api/v1/research-library", headers=other).status_code == 204
    assert client.post("/api/v1/chat", headers=headers, json=payload).json()["answered"]
    assert client.delete("/api/v1/research-library", headers=headers).status_code == 204
    assert not client.post("/api/v1/chat", headers=headers, json=payload).json()[
        "answered"
    ]


def test_deep_research_opt_in_and_invalid_citation(research_client):
    client, calls, synthesized = research_client
    headers = {"X-NexusAI-Research": str(uuid4())}
    payload = {"mode": "research", "question": QUESTION}
    response = client.post("/api/v1/chat", headers=headers, json=payload)
    assert response.json()["answered"]
    assert not response.json()["research_saved"]
    assert len(calls) == 3

    synthesized[0] = "Invented source [W99]."
    response = client.post(
        "/api/v1/chat", headers=headers, json={**payload, "save_research": True}
    )
    assert response.json()["status"] == "invalid_citations"
    assert not response.json()["research_saved"]
    response = client.post(
        "/api/v1/chat",
        headers=headers,
        json={"mode": "research_library", "question": QUESTION},
    )
    assert not response.json()["answered"]
    assert len(calls) == 6


def test_research_rejects_missing_capability_before_inference(research_client):
    client, calls, _ = research_client
    response = client.post(
        "/api/v1/chat",
        json={"mode": "research", "question": QUESTION, "save_research": True},
    )
    assert response.status_code == 403
    assert client.delete("/api/v1/research-library").status_code == 403
    assert not calls


def test_research_requires_cloud(tmp_path):
    app = create_app(
        Settings(environment="testing", data_dir=tmp_path, cloud_enabled=False),
        rag_factory=unexpected_rag,
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat", json={"mode": "research", "question": QUESTION}
        )
    assert response.status_code == 503
