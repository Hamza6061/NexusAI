"""Verified local Ollama generation adapter."""

from math import isfinite
from pathlib import Path
from time import perf_counter
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.interfaces.language_model import GenerationResult

MODEL_NAME = "qwen3:4b-instruct-2507-q4_K_M"
MODEL_DIGEST_PREFIX = "0edcdef34593"
LOCAL_ENDPOINT = "http://127.0.0.1:11434"

CONTEXT_WINDOW = 8192
MAX_OUTPUT_TOKENS = 256
MAX_INPUT_BYTES = 7000
DEFAULT_TIMEOUT = 120.0


class _ModelLock(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    schema_version: Literal[1]
    provider: Literal["ollama"]
    model: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_version: str = Field(min_length=1)


class _ModelRecord(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str
    digest: str


class _Inventory(BaseModel):
    models: list[_ModelRecord]


class _Message(BaseModel):
    model_config = ConfigDict(strict=True)

    role: Literal["assistant"]
    content: str


class _Response(BaseModel):
    model_config = ConfigDict(strict=True)

    model: str
    message: _Message
    done: bool
    done_reason: str
    prompt_eval_count: int = Field(ge=0)
    eval_count: int = Field(gt=0)
    eval_duration: int = Field(gt=0)
    load_duration: int = Field(ge=0)


def _load_lock(path: Path) -> _ModelLock:
    try:
        lock = _ModelLock.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigurationError("Unable to read generation model lock.") from None

    if lock.model != MODEL_NAME or not lock.digest.startswith(MODEL_DIGEST_PREFIX):
        raise ConfigurationError("Unexpected generation model identity.")

    return lock


class OllamaLanguageModel:
    """Generate bounded responses using an approved local model."""

    def __init__(
        self,
        *,
        lock_path: Path = Path("configs/generation-model-lock.json"),
        timeout_seconds: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not isfinite(timeout_seconds)
            or not 1.0 <= timeout_seconds <= 300.0
        ):
            raise ConfigurationError("Invalid generation timeout.")

        self._lock = _load_lock(lock_path)
        self._timeout = timeout_seconds
        self._transport = transport

    @property
    def model_key(self) -> str:
        return f"{self._lock.model}@{self._lock.digest}"

    def _verify_model(self, client: httpx.Client) -> None:
        response = client.get("/api/tags")
        response.raise_for_status()

        inventory = _Inventory.model_validate_json(response.content)

        matching = [
            record for record in inventory.models if record.name == self._lock.model
        ]

        if (
            len(matching) != 1
            or matching[0].digest.removeprefix("sha256:") != self._lock.digest
        ):
            raise ModelUnavailableError("Installed generation model identity mismatch.")

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> GenerationResult:

        for prompt in (system_prompt, user_prompt):
            if not isinstance(prompt, str) or not prompt.strip():
                raise InvalidInputError("Generation prompts cannot be empty.")

        try:
            size = len(system_prompt.encode()) + len(user_prompt.encode())
        except UnicodeEncodeError:
            raise InvalidInputError("Invalid Unicode in generation prompt.") from None

        if size > MAX_INPUT_BYTES:
            raise InvalidInputError("Generation prompt exceeds input budget.")

        started = perf_counter()

        try:
            with httpx.Client(
                base_url=LOCAL_ENDPOINT,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(
                    self._timeout,
                    connect=min(5.0, self._timeout),
                ),
                transport=self._transport,
            ) as client:
                self._verify_model(client)

                response = client.post(
                    "/api/chat",
                    json={
                        "model": self._lock.model,
                        "messages": [
                            {
                                "role": "system",
                                "content": system_prompt,
                            },
                            {
                                "role": "user",
                                "content": user_prompt,
                            },
                        ],
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {
                            "temperature": 0.0,
                            "num_ctx": CONTEXT_WINDOW,
                            "num_predict": MAX_OUTPUT_TOKENS,
                        },
                    },
                )

                response.raise_for_status()

                payload = _Response.model_validate_json(response.content)

        except (httpx.HTTPError, ValidationError):
            raise ModelUnavailableError(
                "Local language model inference failed."
            ) from None

        text = payload.message.content.strip()

        if (
            payload.model != self._lock.model
            or not payload.done
            or payload.done_reason != "stop"
            or not text
            or payload.eval_count > MAX_OUTPUT_TOKENS
            or payload.prompt_eval_count + payload.eval_count > CONTEXT_WINDOW
        ):
            raise ModelUnavailableError("Incomplete or invalid generation response.")

        return GenerationResult(
            text=text,
            model_key=self.model_key,
            input_tokens=payload.prompt_eval_count,
            output_tokens=payload.eval_count,
            elapsed_ms=(perf_counter() - started) * 1000,
            load_ms=payload.load_duration / 1e6,
            tokens_per_second=(payload.eval_count * 1e9 / payload.eval_duration),
        )
