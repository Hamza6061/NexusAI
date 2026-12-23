"""Tests for cloud inference without paid API calls."""

import json

import httpx
import pytest

from nexusai.core.exceptions import ModelUnavailableError
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def test_cloud_generation():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.openai.com"
        assert request.headers["Authorization"] == "Bearer test-key"

        payload = json.loads(request.content)

        assert payload["store"] is False
        assert "tools" not in payload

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
                                "text": "NexusAI cloud inference works.",
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 20,
                },
            },
        )

    model = OpenAIResponsesModel(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    result = model.generate(
        system_prompt="Be helpful.",
        user_prompt="Hello",
    )

    assert result.text == "NexusAI cloud inference works."
    assert result.input_tokens == 10
    assert result.output_tokens == 20


def test_cloud_web_search():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)

        assert payload["tools"] == [{"type": "web_search"}]
        assert payload["max_tool_calls"] == 3

        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Verified result.",
                                "annotations": [
                                    {
                                        "type": "url_citation",
                                        "url": "https://example.org",
                                        "title": "Example source",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 20,
                    "output_tokens": 10,
                },
            },
        )

    model = OpenAIResponsesModel(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    result = model.complete(
        system_prompt="Research assistant.",
        user_prompt="Find evidence.",
        web_search=True,
    )

    assert "[W1]" in result.generation.text
    assert len(result.citations) == 1
    assert result.citations[0].url == "https://example.org"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_cloud_failure(status):
    model = OpenAIResponsesModel(
        api_key="test-key",
        transport=httpx.MockTransport(lambda request: httpx.Response(status)),
    )

    with pytest.raises(ModelUnavailableError):
        model.generate(
            system_prompt="Test",
            user_prompt="Test",
        )


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(ModelUnavailableError):
        OpenAIResponsesModel()


def test_generation_preserves_configured_model_identity():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": "Grounded answer [S1]."}
                        ],
                    }
                ],
            },
        )

    model = OpenAIResponsesModel(
        api_key="test-key", transport=httpx.MockTransport(handler)
    )

    assert model.generate(system_prompt="Test", user_prompt="Test").model_key == (
        model.model_key
    )


def test_generation_rejects_unexpected_cloud_model():
    model = OpenAIResponsesModel(
        api_key="test-key",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "unexpected-model",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "Answer"}],
                        }
                    ],
                },
            )
        ),
    )
    with pytest.raises(ModelUnavailableError):
        model.generate(system_prompt="Test", user_prompt="Test")


def test_source_title_sanitization():
    from nexusai.infrastructure.llms.openai_responses import clean_source_title

    url = "https://example.org/research"
    assert clean_source_title('<visual_element id="e1">', url) == "example.org"
    assert (
        clean_source_title("<b>Research</b> &amp; Science", url) == "Research & Science"
    )
    assert clean_source_title(None, url) == "example.org"
