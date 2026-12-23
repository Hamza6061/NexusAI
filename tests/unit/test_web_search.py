"""Offline tests for the external search provider."""

import httpx
import pytest

from nexusai.core.exceptions import (
    ExternalSearchUnavailableError,
    InvalidInputError,
)
from nexusai.infrastructure.search.searxng import SearxngSearchProvider


def provider_for(payload):
    def handler(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 8888
        assert request.url.path == "/search"
        assert request.url.params["format"] == "json"

        return httpx.Response(200, json=payload)

    return SearxngSearchProvider(
        transport=httpx.MockTransport(handler),
    )


def test_search_returns_external_provenance():
    provider = provider_for(
        {
            "results": [
                {
                    "title": "<strong>Neural networks</strong>",
                    "url": "https://example.org/neural-networks",
                    "content": "Learning occurs through weight adjustment.",
                }
            ]
        }
    )

    result = provider.search("Neural network training")

    assert len(result) == 1
    assert result[0].title == "Neural networks"
    assert result[0].url == "https://example.org/neural-networks"
    assert result[0].provider == "searxng"
    assert result[0].retrieved_at
    assert "Learning occurs" in result[0].text


def test_duplicate_sources_removed():
    source = {
        "title": "Research",
        "url": "https://example.org/research",
        "content": "Research evidence.",
    }

    provider = provider_for({"results": [source, source]})

    assert len(provider.search("Research")) == 1


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///private/data",
        "http://127.0.0.1:8000",
        "http://localhost",
        "https://private.internal/data",
        "https://user:password@example.org/",
        "https://example.org:1234/",
        "https://example.org/bad path",
    ],
)
def test_prohibited_source_urls(url):
    provider = provider_for(
        {"results": [{"title": "Source", "url": url, "content": "Evidence"}]}
    )

    assert not provider.search("Test")


@pytest.mark.parametrize("query", ["", " ", None, "x" * 1001])
def test_invalid_query(query):
    provider = provider_for({"results": []})

    with pytest.raises(InvalidInputError):
        provider.search(query)


@pytest.mark.parametrize("limit", [0, -1, 11, True, 1.5])
def test_invalid_limit(limit):
    provider = provider_for({"results": []})

    with pytest.raises(InvalidInputError):
        provider.search("Research", limit=limit)


def test_empty_results():
    provider = provider_for({"results": []})

    assert provider.search("Research") == ()


@pytest.mark.parametrize(
    "payload",
    [[], {}, {"results": "invalid"}],
)
def test_malformed_response(payload):
    provider = provider_for(payload)

    with pytest.raises(ExternalSearchUnavailableError):
        provider.search("Research")


def test_provider_failure():
    provider = SearxngSearchProvider(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    )

    with pytest.raises(ExternalSearchUnavailableError):
        provider.search("Research")


def test_result_limit():
    provider = provider_for(
        {
            "results": [
                {
                    "title": f"Source {number}",
                    "url": f"https://example.org/{number}",
                    "content": "Relevant evidence",
                }
                for number in range(10)
            ]
        }
    )

    assert len(provider.search("Research", limit=3)) == 3
