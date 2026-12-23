"""Cloud chatbot API integration tests using simulated cloud responses."""

import json
from pathlib import Path
from typing import NoReturn

import httpx
import pytest
from fastapi.testclient import TestClient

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
