"""Offline tests for local language model generation."""

import json

import httpx
import pytest

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.infrastructure.llms.ollama import (
    CONTEXT_WINDOW,
    MAX_INPUT_BYTES,
    MAX_OUTPUT_TOKENS,
    MODEL_DIGEST_PREFIX,
    MODEL_NAME,
    OllamaLanguageModel,
)

DIGEST = MODEL_DIGEST_PREFIX + "a" * 52


@pytest.fixture
def lock_path(tmp_path):
    path = tmp_path / "model-lock.json"

    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provider": "ollama",
                "model": MODEL_NAME,
                "digest": DIGEST,
                "runtime_version": "0.40.25",
            }
        )
    )

    return path


def response_data():
    return {
        "model": MODEL_NAME,
        "message": {
            "role": "assistant",
            "content": "Neural networks learn from data [S1].",
        },
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 180,
        "eval_count": 20,
        "eval_duration": 500_000_000,
        "load_duration": 10_000_000,
    }


def adapter_for(
    lock_path,
    *,
    models=None,
    chat=None,
    requests=None,
):
    def handler(request):
        if requests is not None:
            requests.append(request)

        assert request.url.host == "127.0.0.1"
        assert request.url.port == 11434

        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": (
                        [{"name": MODEL_NAME, "digest": DIGEST}]
                        if models is None
                        else models
                    )
                },
            )

        return httpx.Response(
            200,
            json=response_data() if chat is None else chat,
        )

    return OllamaLanguageModel(
        lock_path=lock_path,
        transport=httpx.MockTransport(handler),
    )


def generate(adapter):
    return adapter.generate(
        system_prompt="Answer using evidence.",
        user_prompt="Explain neural networks.",
    )


def test_generation(lock_path):
    adapter = adapter_for(lock_path)

    result = generate(adapter)

    assert result.text.endswith("[S1].")
    assert result.input_tokens == 180
    assert result.output_tokens == 20
    assert result.load_ms == pytest.approx(10.0)
    assert result.tokens_per_second == pytest.approx(40.0)
    assert result.elapsed_ms >= 0
    assert result.model_key == f"{MODEL_NAME}@{DIGEST}"
    assert result.text not in repr(result)


def test_request_configuration(lock_path):
    requests = []

    adapter = adapter_for(
        lock_path,
        requests=requests,
    )

    generate(adapter)
    generate(adapter)

    assert [request.url.path for request in requests] == [
        "/api/tags",
        "/api/chat",
        "/api/tags",
        "/api/chat",
    ]

    data = json.loads(requests[1].content)

    assert data["model"] == MODEL_NAME
    assert data["stream"] is False
    assert data["keep_alive"] == "10m"
    assert data["options"]["num_ctx"] == CONTEXT_WINDOW
    assert data["options"]["num_predict"] == MAX_OUTPUT_TOKENS
    assert data["options"]["temperature"] == 0.0
    assert data["messages"][0]["role"] == "system"
    assert data["messages"][1]["role"] == "user"


def test_missing_lock(tmp_path):
    with pytest.raises(ConfigurationError):
        OllamaLanguageModel(lock_path=tmp_path / "missing.json")


def test_invalid_json_lock(lock_path):
    lock_path.write_text("{invalid")

    with pytest.raises(ConfigurationError):
        OllamaLanguageModel(lock_path=lock_path)


@pytest.mark.parametrize(
    "change",
    [
        {"model": "unapproved"},
        {"digest": "f" * 64},
        {"digest": "invalid"},
        {"provider": "remote"},
        {"schema_version": 2},
        {"runtime_version": ""},
    ],
)
def test_invalid_lock(lock_path, change):
    data = json.loads(lock_path.read_text())
    data.update(change)
    lock_path.write_text(json.dumps(data))

    with pytest.raises(ConfigurationError):
        OllamaLanguageModel(lock_path=lock_path)


@pytest.mark.parametrize(
    "timeout",
    [0, -1, 301, True, float("nan"), float("inf"), None],
)
def test_timeout_configuration(lock_path, timeout):
    with pytest.raises(ConfigurationError):
        OllamaLanguageModel(
            lock_path=lock_path,
            timeout_seconds=timeout,
        )


@pytest.mark.parametrize(
    "models",
    [
        [],
        [{"name": MODEL_NAME, "digest": "f" * 64}],
        [
            {"name": MODEL_NAME, "digest": DIGEST},
            {"name": MODEL_NAME, "digest": DIGEST},
        ],
        [{"name": "different", "digest": DIGEST}],
    ],
)
def test_model_identity_mismatch(lock_path, models):
    requests = []

    adapter = adapter_for(
        lock_path,
        models=models,
        requests=requests,
    )

    with pytest.raises(ModelUnavailableError):
        generate(adapter)

    assert len(requests) == 1


@pytest.mark.parametrize(
    "prompt",
    [None, "", " ", 123, "x" * (MAX_INPUT_BYTES + 1), "\ud800"],
)
def test_invalid_prompt(lock_path, prompt):
    with pytest.raises(InvalidInputError):
        adapter_for(lock_path).generate(
            system_prompt="Instructions",
            user_prompt=prompt,
        )


@pytest.mark.parametrize(
    "change",
    [
        {"model": "different"},
        {"done": False},
        {"done_reason": "length"},
        {"message": {"role": "assistant", "content": " "}},
        {"message": {"role": "user", "content": "Invalid"}},
        {"eval_count": 0},
        {"eval_count": MAX_OUTPUT_TOKENS + 1},
        {"eval_duration": 0},
        {"prompt_eval_count": -1},
        {"prompt_eval_count": CONTEXT_WINDOW},
        {"load_duration": -1},
        {"done": "true"},
        {"eval_count": "20"},
    ],
)
def test_invalid_generation(lock_path, change):
    chat = response_data()
    chat.update(change)

    with pytest.raises(ModelUnavailableError):
        generate(adapter_for(lock_path, chat=chat))


@pytest.mark.parametrize("status", [301, 400, 404, 500, 503])
def test_http_error(lock_path, status):
    def handler(request):
        return httpx.Response(
            status,
            text="PRIVATE_INTERNAL_DIAGNOSTIC",
        )

    adapter = OllamaLanguageModel(
        lock_path=lock_path,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ModelUnavailableError) as captured:
        generate(adapter)

    assert "PRIVATE_INTERNAL_DIAGNOSTIC" not in str(captured.value)


def test_timeout(lock_path):
    def handler(request):
        raise httpx.ReadTimeout(
            "Synthetic timeout",
            request=request,
        )

    adapter = OllamaLanguageModel(
        lock_path=lock_path,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ModelUnavailableError):
        generate(adapter)


def test_malformed_response(lock_path):
    def handler(request):
        return httpx.Response(200, text="INVALID JSON")

    adapter = OllamaLanguageModel(
        lock_path=lock_path,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ModelUnavailableError):
        generate(adapter)
