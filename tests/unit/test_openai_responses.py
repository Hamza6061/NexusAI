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


def test_stream_complete_provisional_then_authoritative():
    import asyncio
    from contextlib import aclosing

    from nexusai.infrastructure.llms.openai_responses import CloudResult

    async def verify():
        complete = {
            "status": "completed",
            "model": "gpt-6.2-sol",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "Hello world"}],
                }
            ],
            "usage": {"input_tokens": 8, "output_tokens": 3},
        }
        frames = [
            {"type": "response.output_text.delta", "delta": "Hello "},
            {"type": "response.output_text.delta", "delta": "world"},
            {"type": "response.completed", "response": complete},
        ]

        class ProviderStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for frame in frames:
                    yield ("data: " + json.dumps(frame) + "\n\n").encode()

        def handler(request):
            payload = json.loads(request.content)
            assert payload["stream"] is True
            assert payload["store"] is False
            assert "tools" not in payload
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=ProviderStream(),
            )

        model = OpenAIResponsesModel(
            api_key="test-key",
            async_transport=httpx.MockTransport(handler),
        )
        async with aclosing(
            model.stream_complete(system_prompt="System", user_prompt="Hello")
        ) as events:
            assert await anext(events) == "Hello "
            assert await anext(events) == "world"
            result = await anext(events)
            assert isinstance(result, CloudResult)
            assert result.generation.text == "Hello world"
            assert result.generation.output_tokens == 3
            with pytest.raises(StopAsyncIteration):
                await anext(events)

    asyncio.run(verify())


@pytest.mark.parametrize(
    "last_frame",
    [
        None,
        {"type": "response.incomplete"},
        {"type": "response.failed"},
        {"type": "error"},
        {"type": "response.output_text.delta", "delta": 123},
        {"type": "response.completed", "response": {"status": "failed"}},
    ],
)
def test_stream_rejects_interrupted_response(last_frame):
    import asyncio
    from contextlib import aclosing

    async def verify():
        frames = [{"type": "response.output_text.delta", "delta": "partial"}]
        if last_frame is not None:
            frames.append(last_frame)
        body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
        model = OpenAIResponsesModel(
            api_key="test-key",
            async_transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, headers={"content-type": "text/event-stream"}, text=body
                )
            ),
        )
        async with aclosing(
            model.stream_complete(system_prompt="System", user_prompt="Hello")
        ) as events:
            assert await anext(events) == "partial"
            with pytest.raises(ModelUnavailableError):
                await anext(events)

    asyncio.run(verify())


def test_stream_closes_upstream_on_cancellation():
    import asyncio
    from contextlib import aclosing

    async def verify():
        closed = asyncio.Event()

        class ProviderStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                await asyncio.Event().wait()

            async def aclose(self):
                closed.set()

        model = OpenAIResponsesModel(
            api_key="test-key",
            async_transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    stream=ProviderStream(),
                )
            ),
        )

        async def consume():
            async with aclosing(
                model.stream_complete(system_prompt="System", user_prompt="Hello")
            ) as events:
                assert await anext(events) == "partial"
                ready.set()
                await anext(events)

        ready = asyncio.Event()
        task = asyncio.create_task(consume())
        await asyncio.wait_for(ready.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set()

    asyncio.run(verify())
