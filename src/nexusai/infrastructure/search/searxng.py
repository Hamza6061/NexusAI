"""Bounded search through a locally hosted SearXNG service."""

import json
import re
from datetime import UTC, datetime
from html import unescape
from urllib.parse import urlsplit, urlunsplit

import httpx

from nexusai.core.exceptions import (
    ExternalSearchUnavailableError,
    InvalidInputError,
)
from nexusai.domain.interfaces.web_search import WebSearchHit

SEARCH_ENDPOINT = "http://127.0.0.1:8888"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_RESULTS = 10


def _plain_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""

    value = re.sub(r"<[^>]*>", " ", value)

    return " ".join(unescape(value).split())[:limit]


def _source_url(value: object) -> str | None:
    """Accept external HTTP links without fetching their destinations."""

    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2048
        or any(character.isspace() for character in value)
    ):
        return None

    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname

        if (
            parsed.scheme not in ("http", "https")
            or hostname is None
            or "." not in hostname
            or hostname.endswith((".local", ".internal", ".localhost"))
            or re.fullmatch(r"[\d.]+", hostname) is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 80, 443)
        ):
            return None

        return urlunsplit(parsed._replace(fragment=""))

    except ValueError:
        return None


class SearxngSearchProvider:
    """Retrieve externally sourced excerpts through a fixed local endpoint."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._transport = transport

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
    ) -> tuple[WebSearchHit, ...]:

        if not isinstance(query, str) or not query.strip() or len(query) > 1000:
            raise InvalidInputError("Invalid web search query.")

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_RESULTS
        ):
            raise InvalidInputError("Invalid web search result limit.")

        try:
            query.encode()
        except UnicodeEncodeError:
            raise InvalidInputError("Invalid web search query Unicode.") from None

        try:
            with httpx.Client(
                base_url=SEARCH_ENDPOINT,
                timeout=httpx.Timeout(20.0, connect=3.0),
                trust_env=False,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                with client.stream(
                    "GET",
                    "/search",
                    params={
                        "q": query,
                        "format": "json",
                        "categories": "general",
                        "language": "en",
                        "safesearch": 1,
                    },
                    headers={
                        "Accept": "application/json",
                    },
                ) as response:
                    response.raise_for_status()

                    content = bytearray()

                    for block in response.iter_bytes():
                        if len(content) + len(block) > MAX_RESPONSE_BYTES:
                            raise ValueError("Search response too large.")

                        content.extend(block)

            payload = json.loads(content)

            if not isinstance(payload, dict):
                raise ValueError("Invalid search response.")

            rows = payload.get("results")

            if not isinstance(rows, list):
                raise ValueError("Missing search result collection.")

        except (httpx.HTTPError, ValueError):
            raise ExternalSearchUnavailableError(
                "Unable to complete external search."
            ) from None

        results: list[WebSearchHit] = []
        seen: set[str] = set()
        retrieved_at = datetime.now(UTC).isoformat()

        for row in rows:
            if not isinstance(row, dict):
                continue

            url = _source_url(row.get("url"))
            title = _plain_text(row.get("title"), 180)
            text = _plain_text(row.get("content"), 600)

            if url is None or not title or not text or url in seen:
                continue

            seen.add(url)

            results.append(
                WebSearchHit(
                    title=title,
                    url=url,
                    text=text,
                    provider="searxng",
                    retrieved_at=retrieved_at,
                )
            )

            if len(results) >= limit:
                break

        return tuple(results)
