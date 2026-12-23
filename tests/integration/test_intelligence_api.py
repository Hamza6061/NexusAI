"""Offline integration tests for document intelligence endpoints."""

import logging
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api.main import create_app
from nexusai.api.routes import intelligence
from nexusai.application.services.grounded_context import (
    INSUFFICIENT_EVIDENCE,
)
from nexusai.bootstrap import create_rag_service
from nexusai.core.config import Settings
from nexusai.core.exceptions import ModelUnavailableError
from nexusai.domain.interfaces.language_model import GenerationResult

pytestmark = pytest.mark.integration

AI_TEXT = b"Neural networks learn from training data."
FARM_TEXT = b"Rice cultivation requires irrigation."


class FakeEmbedding:
    dimension = 3
    model_key = "api-test-embedding@v1"

    def encode(self, texts):
        vectors = []

        for text in texts:
            lowered = text.lower()

            if "rice" in lowered:
                vectors.append((0.0, 1.0, 0.0))
            elif "unknown" in lowered:
                vectors.append((0.0, 0.0, 1.0))
            else:
                vectors.append((1.0, 0.0, 0.0))

        return tuple(vectors)


class FakeLanguageModel:
    model_key = "api-test-language@v1"

    def __init__(self):
        self.calls = []
        self.text = "Neural networks learn from training data [S1]."

    def generate(self, *, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))

        return GenerationResult(
            text=self.text,
            model_key=self.model_key,
            input_tokens=100,
            output_tokens=12,
            elapsed_ms=20.0,
            load_ms=0.0,
            tokens_per_second=50.0,
        )


@pytest.fixture(autouse=True)
def isolated_api_logging():
    """Preserve logging state between integration tests."""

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
def model():
    return FakeLanguageModel()


@pytest.fixture
def rag(tmp_path, model):
    return create_rag_service(
        database_path=tmp_path / "knowledge.sqlite3",
        embedding_model=FakeEmbedding(),
        language_model=model,
    )


@pytest.fixture
def client(tmp_path, rag):
    app = create_app(
        Settings(environment="testing", data_dir=tmp_path),
        rag_factory=lambda: rag,
    )

    with TestClient(app) as test_client:
        yield test_client


def upload(client, filename="ai.txt", content=AI_TEXT):
    return client.post(
        "/api/v1/documents",
        params={"filename": filename},
        content=content,
        headers={"Content-Type": "application/octet-stream"},
    )


def test_document_upload(client):
    response = upload(client)

    assert response.status_code == 201
    data = response.json()

    assert data["document"]["filename"] == "ai.txt"
    assert data["document"]["format"] == "txt"
    assert data["document"]["sha256"] == sha256(AI_TEXT).hexdigest()
    assert data["document"]["size_bytes"] == len(AI_TEXT)
    assert data["chunk_count"] == 1
    assert data["reused"] is False


def test_private_deployment_binary_upload(tmp_path, rag):
    origin = "https://nexus.example"
    token = "A" * 43
    app = create_app(
        Settings(
            environment="production",
            data_dir=tmp_path,
            deployment_origin=origin,
            deployment_token=SecretStr(token),
        ),
        rag_factory=lambda: rag,
    )
    with TestClient(app, base_url=origin) as client:
        response = client.post(
            "/api/v1/documents",
            params={"filename": "private.txt"},
            auth=("nexus", token),
            headers={"Origin": origin, "Content-Type": "application/octet-stream"},
            content=AI_TEXT,
        )
        assert response.status_code == 201
        assert response.json()["document"]["sha256"] == sha256(AI_TEXT).hexdigest()
        response = client.get("/api/v1/documents", auth=("nexus", token))
        assert response.status_code == 200
        assert response.json()["document_count"] == 1


def test_duplicate_upload(client):
    first = upload(client)
    second = upload(client, filename="duplicate.txt")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["reused"] is True

    assert (
        first.json()["document"]["document_id"]
        == second.json()["document"]["document_id"]
    )


def test_semantic_search(client):
    assert upload(client).status_code == 201
    assert upload(client, "farm.txt", FARM_TEXT).status_code == 201

    response = client.post(
        "/api/v1/search",
        json={"query": "Neural networks", "top_k": 2},
    )

    assert response.status_code == 200

    data = response.json()
    hit = data["hits"][0]

    assert data["result_count"] == 2
    assert hit["document"]["filename"] == "ai.txt"
    assert hit["chunk"]["text"] == AI_TEXT.decode()
    assert hit["chunk"]["page_number"] == 1
    assert hit["chunk"]["start_offset"] == 0
    assert hit["chunk"]["end_offset"] == len(AI_TEXT)
    assert hit["score"] == pytest.approx(1.0)


def test_document_filter(client):
    upload(client)
    farm = upload(client, "farm.txt", FARM_TEXT).json()

    response = client.post(
        "/api/v1/search",
        json={
            "query": "Neural networks",
            "document_id": farm["document"]["document_id"],
        },
    )

    assert response.status_code == 200

    hits = response.json()["hits"]

    assert len(hits) == 1
    assert hits[0]["document"]["filename"] == "farm.txt"


def test_missing_page_filter(client):
    upload(client)

    response = client.post(
        "/api/v1/search",
        json={"query": "Neural networks", "page_number": 999},
    )

    assert response.status_code == 200
    assert response.json()["hits"] == []


def test_grounded_answer(client, model):
    document = upload(client).json()["document"]

    response = client.post(
        "/api/v1/ask",
        json={"question": "How do neural networks learn?"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "answered"
    assert data["answered"] is True
    assert "[S1]" in data["answer"]
    assert data["citation_count"] == 1
    assert data["citations"][0]["document_id"] == document["document_id"]
    assert data["citations"][0]["filename"] == "ai.txt"
    assert data["citations"][0]["text"] == AI_TEXT.decode()
    assert data["generation"]["output_tokens"] == 12
    assert len(model.calls) == 1


def test_empty_knowledge_abstention(client, model):
    response = client.post(
        "/api/v1/ask",
        json={"question": "Explain neural networks."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_evidence"
    assert response.json()["answer"] == INSUFFICIENT_EVIDENCE
    assert response.json()["citations"] == []
    assert response.json()["generation"] is None
    assert not model.calls


def test_low_similarity_abstention(client, model):
    upload(client)

    response = client.post(
        "/api/v1/ask",
        json={"question": "unknown topic"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_evidence"
    assert not model.calls


def test_invalid_model_citation(client, model):
    upload(client)
    model.text = "PRIVATE_UNVERIFIED_ANSWER [S999]."

    response = client.post(
        "/api/v1/ask",
        json={"question": "Explain neural networks."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "invalid_citations"
    assert response.json()["citations"] == []
    assert "PRIVATE_UNVERIFIED_ANSWER" not in response.text


def test_missing_document_filter(client):
    upload(client)

    response = client.post(
        "/api/v1/ask",
        json={
            "question": "Explain neural networks.",
            "document_id": str(uuid4()),
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_evidence"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "a" * 1001},
        {"question": "AI", "top_k": 0},
        {"question": "AI", "top_k": 21},
        {"question": "AI", "top_k": True},
        {"question": "AI", "top_k": "1"},
        {"question": "AI", "page_number": 0},
        {"question": "AI", "document_id": "invalid"},
        {"question": "AI", "unexpected": True},
    ],
)
def test_invalid_question_payload(client, payload):
    response = client.post("/api/v1/ask", json=payload)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": ""},
        {"query": " "},
        {"query": "AI", "top_k": 21},
    ],
)
def test_invalid_search_payload(client, payload):
    response = client.post("/api/v1/search", json=payload)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "filename,content,status",
    [
        ("notes.txt", b"", 400),
        ("../notes.txt", b"Hello", 400),
        ("notes.txt", b"\xff", 415),
        ("program.exe", b"Hello", 415),
        ("document.pdf", b"Fake PDF", 415),
    ],
)
def test_invalid_document(client, filename, content, status):
    response = upload(client, filename, content)

    assert response.status_code == status


def test_unsupported_media_type(client):
    response = client.post(
        "/api/v1/documents",
        params={"filename": "notes.txt"},
        content=b"Hello",
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 415


def test_missing_filename(client):
    response = client.post(
        "/api/v1/documents",
        content=b"Hello",
        headers={"Content-Type": "application/octet-stream"},
    )

    assert response.status_code == 422


def test_upload_limit_boundary(client, monkeypatch):
    monkeypatch.setattr(intelligence, "MAX_UPLOAD_BYTES", 4)

    assert upload(client, content=b"word").status_code == 201
    assert upload(client, content=b"words").status_code == 413


def test_lazy_initialization(tmp_path, rag):
    calls = []

    def factory():
        calls.append(True)
        return rag

    app = create_app(
        Settings(environment="testing", data_dir=tmp_path),
        rag_factory=factory,
    )

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/openapi.json").status_code == 200
        assert not calls

        assert upload(client).status_code == 201

        assert (
            client.post(
                "/api/v1/search",
                json={"query": "AI"},
            ).status_code
            == 200
        )

        assert len(calls) == 1


@pytest.mark.parametrize("hybrid", [False, True])
def test_default_runtime_factory(tmp_path, monkeypatch, rag, hybrid):
    calls = []

    def factory(*, database_path, device, hybrid_retrieval):
        calls.append((database_path, device, hybrid_retrieval))
        return rag

    monkeypatch.setattr(
        "nexusai.bootstrap.create_rag_service",
        factory,
    )

    with TestClient(
        create_app(
            Settings(environment="testing", data_dir=tmp_path, hybrid_retrieval=hybrid)
        )
    ) as client:
        assert upload(client).status_code == 201

    assert calls == [(tmp_path / "database" / "nexusai.sqlite3", "cpu", hybrid)]


def test_model_unavailable(tmp_path):
    def factory():
        raise ModelUnavailableError("Local model unavailable.")

    with TestClient(
        create_app(
            Settings(environment="testing", data_dir=tmp_path),
            rag_factory=factory,
        )
    ) as client:
        response = client.post(
            "/api/v1/ask",
            json={"question": "Explain AI."},
        )

    assert response.status_code == 503


def parse_stream_events(response):
    import json

    events = []

    for block in response.text.split("\n\n"):
        if not block or block.startswith(":"):
            continue

        lines = block.splitlines()

        assert lines[0].startswith("event: ")
        assert lines[1].startswith("data: ")

        events.append(
            (
                lines[0].removeprefix("event: "),
                json.loads(lines[1].removeprefix("data: ")),
            )
        )

    return events


def test_stream_grounded_answer(client):
    assert upload(client).status_code == 201

    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "How do neural networks learn?"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"

    events = parse_stream_events(response)

    assert events[0] == ("processing", {"status": "processing"})
    assert events[-1][0] == "result"

    result = events[-1][1]

    assert result["answered"] is True
    assert result["citation_count"] == 1
    assert result["citations"][0]["filename"] == "ai.txt"
    assert "[S1]" in result["answer"]


def test_stream_abstention(client, model):
    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "Explain neural networks."},
    )

    result = parse_stream_events(response)[-1][1]

    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []
    assert not model.calls


def test_stream_invalid_citation(client, model):
    upload(client)
    model.text = "PRIVATE_UNVERIFIED_STREAM [S999]."

    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "Explain neural networks."},
    )

    result = parse_stream_events(response)[-1][1]

    assert result["status"] == "invalid_citations"
    assert result["citations"] == []
    assert "PRIVATE_UNVERIFIED_STREAM" not in response.text


def test_stream_invalid_request(client):
    response = client.post(
        "/api/v1/ask/stream",
        json={"question": ""},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_stream_provider_failure(client, model, monkeypatch):
    upload(client)

    def unavailable(**kwargs):
        raise ModelUnavailableError("Local model unavailable.")

    monkeypatch.setattr(model, "generate", unavailable)

    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "Explain neural networks."},
    )

    events = parse_stream_events(response)

    assert events[-1][0] == "error"
    assert events[-1][1]["status_code"] == 503


def test_stream_unexpected_failure(client, model, monkeypatch):
    upload(client)

    def unavailable(**kwargs):
        raise RuntimeError("PRIVATE_INTERNAL_STREAM_ERROR")

    monkeypatch.setattr(model, "generate", unavailable)

    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "Explain neural networks."},
    )

    events = parse_stream_events(response)

    assert events[-1][0] == "error"
    assert events[-1][1]["status_code"] == 500
    assert "PRIVATE_INTERNAL_STREAM_ERROR" not in response.text


def test_stream_heartbeat(client, model, monkeypatch):
    from time import sleep

    from nexusai.api.routes import streaming

    upload(client)

    original = model.generate

    def delayed(**kwargs):
        sleep(0.05)
        return original(**kwargs)

    monkeypatch.setattr(model, "generate", delayed)
    monkeypatch.setattr(streaming, "HEARTBEAT_SECONDS", 0.005)

    response = client.post(
        "/api/v1/ask/stream",
        json={"question": "Explain neural networks."},
    )

    assert ": keep-alive" in response.text
    assert parse_stream_events(response)[-1][0] == "result"


def test_stream_openapi_registration(client):
    specification = client.get("/openapi.json").json()

    assert "/api/v1/ask/stream" in specification["paths"]


def test_workspace_assets(client):
    for path, media_type in (
        ("/", "text/html"),
        ("/workspace.css", "text/css"),
        ("/workspace.js", "application/javascript"),
        ("/markdown.js", "application/javascript"),
        ("/chat-stream.js", "application/javascript"),
    ):
        response = client.get(path)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(media_type)
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]

    workspace = client.get("/")
    assert "Intelligence Studio" in workspace.text
    assert 'src="/markdown.js"' in workspace.text
    assert 'src="/chat-stream.js"' in workspace.text
    assert "img-src 'self' blob:" in workspace.headers["content-security-policy"]
    assert "script-src 'self'" in workspace.headers["content-security-policy"]


def test_persistent_document_catalogue(client):
    initial = client.get("/api/v1/documents")

    assert initial.status_code == 200
    assert initial.json() == {
        "documents": [],
        "document_count": 0,
    }

    assert upload(client).status_code == 201
    assert upload(client, "farm.txt", FARM_TEXT).status_code == 201
    assert upload(client, "duplicate.txt").status_code == 200

    response = client.get("/api/v1/documents")

    assert response.status_code == 200

    data = response.json()

    assert data["document_count"] == 2
    assert {item["document"]["filename"] for item in data["documents"]} == {
        "ai.txt",
        "farm.txt",
    }

    assert all(item["chunk_count"] == 1 for item in data["documents"])
    assert AI_TEXT.decode() not in response.text


def test_conversational_followup(client, model):
    import json

    assert upload(client, "farm.txt", FARM_TEXT).status_code == 201

    baseline = client.post(
        "/api/v1/ask",
        json={"question": "What does it require?"},
    )

    assert baseline.json()["status"] == "insufficient_evidence"

    model.text = "Rice cultivation requires irrigation [S1]."

    response = client.post(
        "/api/v1/ask/stream",
        json={
            "question": "What does it require?",
            "previous_question": "How is rice cultivated?",
        },
    )

    events = parse_stream_events(response)
    result = events[-1][1]

    assert result["answered"] is True
    assert result["citations"][0]["filename"] == "farm.txt"

    system_prompt, user_prompt = model.calls[-1]
    payload = json.loads(user_prompt)

    assert payload["question"] == "What does it require?"
    assert payload["previous_question"] == "How is rice cultivated?"
    assert "It is not evidence" in system_prompt


@pytest.mark.parametrize(
    "previous",
    ["", "   ", "x" * 401, 123],
)
def test_invalid_previous_question(client, previous):
    response = client.post(
        "/api/v1/ask",
        json={
            "question": "Explain this.",
            "previous_question": previous,
        },
    )

    assert response.status_code == 422


def test_general_chat(client, model):
    model.text = "Artificial intelligence enables pattern learning."

    response = client.post(
        "/api/v1/chat",
        json={
            "question": "What is artificial intelligence?",
            "mode": "general",
        },
    )

    assert response.status_code == 200

    result = response.json()

    assert result["answered"] is True
    assert result["mode"] == "general"
    assert result["citations"] == []
    assert result["web_results"] == []
    assert len(model.calls) == 1


def test_document_chat(client, model):
    assert upload(client).status_code == 201

    response = client.post(
        "/api/v1/chat",
        json={
            "question": "How do neural networks learn?",
            "mode": "documents",
        },
    )

    assert response.status_code == 200
    result = response.json()

    assert result["answered"] is True
    assert result["citations"][0]["kind"] == "document"


def test_web_search_disabled(client):
    response = client.post(
        "/api/v1/chat",
        json={
            "question": "Latest AI research",
            "mode": "web",
        },
    )

    assert response.status_code == 503


def test_web_and_combined_chat(tmp_path, rag, model, monkeypatch):
    from nexusai.domain.interfaces.web_search import WebSearchHit
    from nexusai.infrastructure.search.searxng import SearxngSearchProvider

    queries = []

    def search(provider, query, *, limit=5):
        queries.append(query)

        return (
            WebSearchHit(
                title="Public research",
                url="https://example.org/research",
                text="Neural networks learn from data.",
                provider="test",
                retrieved_at="2026-12-23T00:00:00+00:00",
            ),
        )

    monkeypatch.setattr(SearxngSearchProvider, "search", search)

    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            web_search_enabled=True,
        ),
        rag_factory=lambda: rag,
    )

    with TestClient(app) as client:
        model.text = "Neural networks learn from data [W1]."

        response = client.post(
            "/api/v1/chat",
            json={
                "question": "How do neural networks learn?",
                "previous_question": "PRIVATE_CONTEXT",
                "mode": "web",
            },
        )

        assert response.status_code == 200
        assert response.json()["answered"] is True
        assert response.json()["citations"][0]["kind"] == "web"
        assert queries == ["How do neural networks learn?"]

        assert upload(client).status_code == 201

        model.text = "Training data is used [S1]. Research agrees [W1]."

        response = client.post(
            "/api/v1/chat",
            json={
                "question": "How do neural networks learn?",
                "mode": "combined",
            },
        )

        assert response.status_code == 200

        assert {source["kind"] for source in response.json()["citations"]} == {
            "document",
            "web",
        }

        model.text = "Fabricated source [W999]."

        response = client.post(
            "/api/v1/chat",
            json={
                "question": "How do neural networks learn?",
                "mode": "web",
            },
        )

        assert response.json()["status"] == "invalid_citations"
        assert "Fabricated source" not in response.text


def test_general_chat_stream(client, model):
    model.text = "AI is a field of computer science."

    response = client.post(
        "/api/v1/chat/stream",
        json={"question": "Explain AI.", "mode": "general"},
    )

    events = parse_stream_events(response)

    assert events[0][0] == "processing"
    assert events[-1][0] == "result"
    assert events[-1][1]["answered"] is True


def test_chat_rejects_cross_origin(client):
    response = client.post(
        "/api/v1/chat",
        json={"question": "Explain AI."},
        headers={"Origin": "https://untrusted.example"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("mode", "page_number", "synthesis", "expected_status", "calls_expected"),
    [
        ("documents", 1, "The private value is 7482 [S1].", "answered", 1),
        ("documents", 2, "", "insufficient_evidence", 0),
        (
            "combined",
            1,
            "The private value is 7482 [S1]. Public research says 91 [W1].",
            "answered",
            2,
        ),
        ("combined", 1, "Invented evidence [W999].", "invalid_citations", 2),
        ("combined", 2, "", "answered", 1),
        (
            "combined",
            1,
            "The available sources do not contain sufficient evidence to answer this question.",
            "insufficient_evidence",
            2,
        ),
    ],
)
def test_cloud_knowledge_modes(
    monkeypatch,
    tmp_path,
    mode,
    page_number,
    synthesis,
    expected_status,
    calls_expected,
):
    import json

    import httpx

    from nexusai.api import cloud_chat
    from nexusai.infrastructure.llms import openai_responses

    model_class = openai_responses.OpenAIResponsesModel
    calls = []
    question = "What are the research values?"
    private_text = "Internal project PRIVATE_EVIDENCE_7482 records value 7482."

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["store"] is False
        if body.get("tools"):
            assert body["input"] == question
            assert body["tool_choice"] == "required"
            assert "PRIVATE_EVIDENCE_7482" not in request.content.decode()
            assert "PRIVATE_PREVIOUS" not in request.content.decode()
            output = [
                {"type": "web_search_call"},
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Public research says 91.",
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "title": "Public research",
                                    "url": "https://example.org/research",
                                }
                            ],
                        }
                    ],
                },
            ]
        else:
            assert "tool_choice" not in body
            assert private_text in body["input"]
            assert "PRIVATE_PREVIOUS" in body["input"]
            if mode == "combined":
                prompt = json.loads(body["input"])
                assert prompt["external_research"]["sources"][0]["source_id"] == "W1"
                assert (
                    "Public research says 91" in prompt["external_research"]["summary"]
                )
                assert prompt["internal_sources"][0]["source_id"] == "S1"
            output = [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": synthesis}],
                }
            ]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": output,
                "usage": {"input_tokens": 20, "output_tokens": 10},
            },
        )

    def cloud_factory(**kwargs):
        return model_class(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
            **kwargs,
        )

    monkeypatch.setattr(openai_responses, "OpenAIResponsesModel", cloud_factory)
    monkeypatch.setattr(cloud_chat, "OpenAIResponsesModel", cloud_factory)

    def runtime_factory(**kwargs):
        assert isinstance(kwargs["language_model"], model_class)
        return create_rag_service(embedding_model=FakeEmbedding(), **kwargs)

    monkeypatch.setattr("nexusai.bootstrap.create_rag_service", runtime_factory)

    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            cloud_enabled=True,
            web_search_enabled=True,
            cloud_model="gpt-6.2-sol",
        )
    )

    with TestClient(app) as client:
        uploaded = upload(client, content=private_text.encode())
        assert uploaded.status_code == 201
        document_id = uploaded.json()["document"]["document_id"]
        assert not calls
        response = client.post(
            "/api/v1/chat",
            json={
                "question": question,
                "previous_question": "PRIVATE_PREVIOUS",
                "mode": mode,
                "document_id": document_id,
                "page_number": page_number,
            },
        )

    assert response.status_code == 200
    result = response.json()
    assert result["mode"] == mode
    assert result["status"] == expected_status
    assert len(calls) == calls_expected

    if calls_expected:
        assert result["generation"]["input_tokens"] == 20 * calls_expected
        assert result["generation"]["output_tokens"] == 10 * calls_expected
    else:
        assert result["generation"] is None

    if expected_status == "answered":
        expected_kinds = (
            {"document"}
            if mode == "documents"
            else {"document", "web"}
            if page_number == 1
            else {"web"}
        )
        assert {source["kind"] for source in result["citations"]} == expected_kinds
        if mode == "combined":
            assert all(
                not source["text"]
                for source in result["citations"]
                if source["kind"] == "web"
            )
        if page_number == 2:
            assert "No relevant internal document evidence" in result["answer"]
    else:
        assert not result["citations"]
        assert not result["answered"]
        assert "W999" not in result["answer"]


def test_cloud_combined_requires_enabled_web(tmp_path):
    def unexpected_runtime():
        raise AssertionError("Disabled web research must not initialize the engine.")

    app = create_app(
        Settings(
            environment="testing",
            data_dir=tmp_path,
            cloud_enabled=True,
            web_search_enabled=False,
        ),
        rag_factory=unexpected_runtime,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={"question": "Research AI.", "mode": "combined"},
        )

    assert response.status_code == 503
