"""Cloud language model integration using the OpenAI Responses API."""

import asyncio
import json
import os
import re
from base64 import b64encode
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from html import unescape
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from nexusai.core.exceptions import InvalidInputError, ModelUnavailableError
from nexusai.core.usage_context import reserve_cloud_call
from nexusai.domain.interfaces.language_model import GenerationResult
from nexusai.domain.interfaces.tool_model import (
    MAX_NATIVE_OUTPUT_BYTES,
    NativeFunctionCall,
    NativeToolTurn,
    is_tool_name,
    provider_tools,
)

API_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6.2-sol"


@dataclass(frozen=True, slots=True)
class CloudCitation:
    source_id: str
    title: str
    url: str


@dataclass(frozen=True, slots=True)
class CloudResult:
    generation: GenerationResult
    citations: tuple[CloudCitation, ...]


def valid_url(value: object) -> bool:
    if (
        not isinstance(value, str)
        or len(value) > 4096
        or any(
            character.isspace() or not character.isprintable() for character in value
        )
    ):
        return False

    try:
        url = urlsplit(value)
        return (
            url.scheme in {"http", "https"}
            and bool(url.hostname)
            and url.username is None
            and url.password is None
        )
    except ValueError:
        return False


def clean_source_title(value: object, url: str) -> str:
    """Remove provider markup and use a readable hostname when missing."""
    title = unescape(value) if isinstance(value, str) else ""
    title = re.sub(r"<[^>]*>", " ", title)
    title = " ".join(title.split())
    title = "".join(character for character in title if character.isprintable())
    return (title or urlsplit(url).hostname or "Web source")[:300]


class OpenAIResponsesModel:
    """Generate responses through a fixed, authenticated cloud endpoint."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._model = model
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")

        if not self._api_key:
            raise ModelUnavailableError("OpenAI API key is not configured.")

        self._transport = transport
        self._async_transport = async_transport

    @property
    def model_key(self) -> str:
        return self._model

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> GenerationResult:
        result = self.complete(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        ).generation

        if result.model_key != self.model_key:
            raise ModelUnavailableError("Unexpected cloud generation model.")

        return result

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        web_search: bool = False,
        auto_search: bool = False,
    ) -> CloudResult:
        payload: dict[str, object] = {
            "model": self._model,
            "instructions": system_prompt,
            "input": user_prompt,
            "store": False,
            "reasoning": {"effort": "low"},
            "max_output_tokens": 4000,
        }

        if web_search or auto_search:
            payload["tools"] = [{"type": "web_search"}]
            payload["tool_choice"] = "required" if web_search else "auto"
            payload["max_tool_calls"] = 3

        return self._request(payload, web_search=web_search, auto_search=auto_search)

    async def stream_complete(
        self, *, system_prompt: str, user_prompt: str
    ) -> AsyncGenerator[str | CloudResult, None]:
        """Stream tool-free text; only a completed response is authoritative."""
        payload: dict[str, object] = {
            "model": self._model,
            "instructions": system_prompt,
            "input": user_prompt,
            "store": False,
            "reasoning": {"effort": "low"},
            "max_output_tokens": 4000,
            "stream": True,
        }
        reservation = await asyncio.to_thread(reserve_cloud_call, payload)
        started = perf_counter()
        result: CloudResult | None = None
        size = 0
        try:
            async with (
                asyncio.timeout(240),
                httpx.AsyncClient(
                    timeout=180.0,
                    transport=self._async_transport,
                    trust_env=False,
                    follow_redirects=False,
                ) as client,
            ):
                async with client.stream(
                    "POST",
                    API_URL,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Accept": "text/event-stream",
                    },
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    if not response.headers.get("content-type", "").startswith(
                        "text/event-stream"
                    ):
                        raise ModelUnavailableError(
                            "Invalid cloud stream content type."
                        )
                    lines: list[str] = []
                    event_size = 0
                    async for line in response.aiter_lines():
                        if line.startswith("data:"):
                            value = line[5:].lstrip(" ")
                            event_size += len(value)
                            if event_size > 1_000_000 or len(lines) >= 1024:
                                raise ModelUnavailableError(
                                    "Cloud event exceeds limit."
                                )
                            lines.append(value)
                        elif not line and lines:
                            data = json.loads("\n".join(lines))
                            lines.clear()
                            event_size = 0
                            if not isinstance(data, dict):
                                raise ModelUnavailableError("Invalid cloud event.")
                            event = data.get("type")
                            if event == "response.output_text.delta":
                                delta = data.get("delta")
                                if not isinstance(delta, str):
                                    raise ModelUnavailableError("Invalid cloud delta.")
                                size += len(delta)
                                if size > 200_000:
                                    raise ModelUnavailableError(
                                        "Cloud answer exceeds limit."
                                    )
                                if delta:
                                    yield delta
                            elif event == "response.completed":
                                if reservation is not None:
                                    await asyncio.to_thread(
                                        reservation.settle, data.get("response")
                                    )
                                result = self._parse_response(
                                    data.get("response"), started
                                )
                                if (
                                    result.citations
                                    or len(result.generation.text) > 200_000
                                    or result.generation.model_key != self.model_key
                                ):
                                    raise ModelUnavailableError(
                                        "Unexpected cloud response."
                                    )
                                break
                            elif event in {
                                "response.failed",
                                "response.incomplete",
                                "error",
                            }:
                                raise ModelUnavailableError(
                                    "Cloud stream was interrupted."
                                )
        except (httpx.HTTPError, ValueError, TimeoutError) as error:
            raise ModelUnavailableError("Cloud streaming request failed.") from error

        if result is None:
            raise ModelUnavailableError(
                "Cloud stream ended without a completed response."
            )
        yield result

    def analyze_image(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes,
        media_type: str,
    ) -> GenerationResult:
        """Send prepared image pixels with text; never expose web or other tools."""
        if media_type not in {"image/jpeg", "image/png"} or not image_bytes:
            raise InvalidInputError("Invalid prepared image.")
        if len(image_bytes) > 8 * 1024 * 1024:
            raise InvalidInputError("Prepared image exceeds the cloud upload limit.")
        image_url = f"data:{media_type};base64," + b64encode(image_bytes).decode(
            "ascii"
        )
        payload: dict[str, object] = {
            "model": self._model,
            "instructions": system_prompt,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": user_prompt},
                        {
                            "type": "input_image",
                            "image_url": image_url,
                            "detail": "high",
                        },
                    ],
                }
            ],
            "store": False,
            "reasoning": {"effort": "low"},
            "max_output_tokens": 4000,
        }
        result = self._request(payload)
        if result.citations or result.generation.model_key != self.model_key:
            raise ModelUnavailableError("Unexpected image analysis provider response.")
        return result.generation

    def _request(
        self,
        payload: dict[str, object],
        *,
        web_search: bool = False,
        auto_search: bool = False,
    ) -> CloudResult:
        started = perf_counter()
        data = self._request_data(payload)
        return self._parse_response(
            data, started, web_search=web_search, auto_search=auto_search
        )

    def _request_data(self, payload: dict[str, object]) -> object:
        reservation = reserve_cloud_call(payload)

        try:
            with httpx.Client(
                timeout=180.0,
                transport=self._transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(
                    API_URL,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )

            if response.is_error:
                raise ModelUnavailableError(
                    f"Cloud inference failed with HTTP {response.status_code}."
                )

            data = response.json()

        except (httpx.HTTPError, ValueError) as error:
            raise ModelUnavailableError("Cloud inference request failed.") from error

        if reservation is not None:
            reservation.settle(data)
        return data

    def complete_tool_turn(
        self,
        *,
        system_prompt: str,
        input_items: list[dict[str, object]],
        allow_tool: bool,
        include_mcp: bool = False,
    ) -> NativeToolTurn:
        """Run one metered native function turn, without remote tools or web."""
        started = perf_counter()
        data = self._request_data(
            {
                "model": self._model,
                "instructions": system_prompt,
                "input": input_items,
                "store": False,
                "reasoning": {"effort": "low"},
                "include": ["reasoning.encrypted_content"],
                "max_output_tokens": 4000,
                "tools": provider_tools(include_mcp=include_mcp),
                "tool_choice": "auto" if allow_tool else "none",
                "parallel_tool_calls": False,
            }
        )
        if not isinstance(data, dict) or data.get("status") != "completed":
            raise ModelUnavailableError("Native tool inference did not complete.")
        if data.get("model") != self.model_key:
            raise ModelUnavailableError("Unexpected native tool model.")
        output = data.get("output")
        if not isinstance(output, list) or not 1 <= len(output) <= 16:
            raise ModelUnavailableError("Invalid native tool response.")
        try:
            size = len(
                json.dumps(output, ensure_ascii=False, allow_nan=False).encode("utf-8")
            )
        except (ValueError, RecursionError) as error:
            raise ModelUnavailableError("Invalid native tool output.") from error
        if size > MAX_NATIVE_OUTPUT_BYTES:
            raise ModelUnavailableError("Native tool output exceeds limit.")
        items: list[dict[str, object]] = []
        requested: NativeFunctionCall | None = None
        passages: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                raise ModelUnavailableError("Invalid native tool item.")
            items.append(item)
            kind = item.get("type")
            if kind == "reasoning":
                # Opaque, never included in the answer or persisted.
                continue
            if kind == "function_call":
                name, call_id, arguments = (
                    item.get("name"),
                    item.get("call_id"),
                    item.get("arguments"),
                )
                if (
                    not allow_tool
                    or requested is not None
                    or not is_tool_name(name, include_mcp=include_mcp)
                    or not isinstance(call_id, str)
                    or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", call_id) is None
                    or not isinstance(arguments, str)
                    or len(arguments) > 12000
                    or item.get("status") not in (None, "completed")
                ):
                    raise ModelUnavailableError("Unapproved native function call.")
                requested = NativeFunctionCall(call_id, name, arguments)
                continue
            if (
                kind != "message"
                or item.get("role") != "assistant"
                or item.get("status") not in (None, "completed")
            ):
                raise ModelUnavailableError("Unexpected native tool item.")
            content = item.get("content")
            if not isinstance(content, list):
                raise ModelUnavailableError("Invalid native tool message.")
            for part in content:
                if (
                    not isinstance(part, dict)
                    or part.get("type") != "output_text"
                    or not isinstance(part.get("text"), str)
                    or part.get("annotations")
                ):
                    raise ModelUnavailableError("Unsupported native tool message.")
                passages.append(part["text"])
        answer = "\n\n".join(passages).strip() if requested is None else ""
        if requested is None and (not answer or len(answer) > 12000):
            raise ModelUnavailableError("Invalid native agent answer.")
        generation = self._generation(data, started, answer)
        return NativeToolTurn(generation, requested, tuple(items))

    def _parse_response(
        self,
        data: object,
        started: float,
        *,
        web_search: bool = False,
        auto_search: bool = False,
    ) -> CloudResult:
        if not isinstance(data, dict) or data.get("status") != "completed":
            raise ModelUnavailableError("Cloud inference did not complete.")

        passages: list[str] = []
        citations: dict[str, CloudCitation] = {}

        output = data.get("output", [])

        if not isinstance(output, list):
            raise ModelUnavailableError("Invalid cloud response.")

        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue

            content = item.get("content", [])

            if not isinstance(content, list):
                continue

            for part in content:
                if not isinstance(part, dict):
                    continue

                if part.get("type") != "output_text":
                    continue

                text = part.get("text")

                if not isinstance(text, str):
                    continue

                replacements: list[tuple[int, int, str]] = []
                annotations = part.get("annotations", [])

                if isinstance(annotations, list):
                    for annotation in annotations:
                        if not isinstance(annotation, dict):
                            continue

                        if annotation.get("type") != "url_citation":
                            continue

                        url = annotation.get("url")

                        if not isinstance(url, str) or not valid_url(url):
                            continue

                        if url not in citations:
                            citations[url] = CloudCitation(
                                source_id=f"W{len(citations) + 1}",
                                title=clean_source_title(annotation.get("title"), url),
                                url=url,
                            )

                        source = citations[url]
                        start = annotation.get("start_index")
                        end = annotation.get("end_index")

                        if (
                            isinstance(start, int)
                            and isinstance(end, int)
                            and 0 <= start < end <= len(text)
                        ):
                            replacements.append((start, end, f"[{source.source_id}]"))

                boundary = len(text)

                for start, end, reference in sorted(
                    replacements,
                    reverse=True,
                ):
                    if end <= boundary:
                        text = text[:start] + reference + text[end:]
                        boundary = start

                passages.append(text)

        answer = "\n\n".join(passages).strip()

        if not answer:
            raise ModelUnavailableError("Cloud model returned no answer.")

        used_web = any(
            isinstance(item, dict) and item.get("type") == "web_search_call"
            for item in output
        )

        if used_web and not (web_search or auto_search):
            raise ModelUnavailableError("Unexpected web search in tool-free inference.")

        if (web_search or (auto_search and used_web)) and not citations:
            raise ModelUnavailableError("Web research returned no valid citations.")

        missing = [
            f"[{source.source_id}]"
            for source in citations.values()
            if f"[{source.source_id}]" not in answer
        ]

        if missing:
            answer += "\n\nSources: " + " ".join(missing)

        return CloudResult(
            generation=self._generation(data, started, answer),
            citations=tuple(citations.values()),
        )

    def _generation(
        self, data: dict[str, object], started: float, answer: str
    ) -> GenerationResult:
        usage = data.get("usage") or {}

        if not isinstance(usage, dict):
            raise ModelUnavailableError("Invalid cloud usage metrics.")

        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)

        if (
            type(input_tokens) is not int
            or type(output_tokens) is not int
            or input_tokens < 0
            or output_tokens < 0
        ):
            raise ModelUnavailableError("Invalid cloud token counts.")

        elapsed = (perf_counter() - started) * 1000

        return GenerationResult(
            text=answer,
            model_key=str(data.get("model") or self.model_key),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            elapsed_ms=elapsed,
            load_ms=0.0,
            tokens_per_second=(
                output_tokens / (elapsed / 1000) if elapsed > 0 else 0.0
            ),
        )
