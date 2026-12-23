"""Cloud language model integration using the OpenAI Responses API."""

import os
import re
from base64 import b64encode
from dataclasses import dataclass
from html import unescape
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from nexusai.core.exceptions import InvalidInputError, ModelUnavailableError
from nexusai.domain.interfaces.language_model import GenerationResult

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
    ) -> None:
        self._model = model
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")

        if not self._api_key:
            raise ModelUnavailableError("OpenAI API key is not configured.")

        self._transport = transport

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

        return CloudResult(
            generation=GenerationResult(
                text=answer,
                model_key=str(data.get("model") or self.model_key),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                elapsed_ms=elapsed,
                load_ms=0.0,
                tokens_per_second=(
                    output_tokens / (elapsed / 1000) if elapsed > 0 else 0.0
                ),
            ),
            citations=tuple(citations.values()),
        )
