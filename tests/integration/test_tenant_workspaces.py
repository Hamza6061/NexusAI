"""Cross-account authorization regressions; no live provider calls."""

from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from nexusai.api.main import create_app
from nexusai.bootstrap import create_rag_service
from nexusai.core.config import Settings
from nexusai.domain.interfaces.language_model import GenerationResult
from nexusai.infrastructure.repositories.research_store import SQLiteResearchStore

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
HEADERS = {"Origin": ORIGIN}
PASSWORD = "private pilot test password"
WORKSPACE = "X-NexusAI-Workspace"


class TenantTestEmbedding:
    dimension = 2
    model_key = "tenant-test@v1"

    def encode(self, texts):
        return tuple(
            (0.0, 1.0) if "rice" in text.lower() else (1.0, 0.0) for text in texts
        )


class TenantTestModel:
    model_key = "tenant-test-model"

    def generate(self, *, system_prompt, user_prompt):
        return GenerationResult(
            text="The document discusses training [S1].",
            model_key=self.model_key,
            input_tokens=10,
            output_tokens=10,
            elapsed_ms=10,
            load_ms=0,
            tokens_per_second=10,
        )


def settings(tmp_path: Path, **overrides):
    return Settings(
        **{
            "environment": "production",
            "data_dir": tmp_path,
            "deployment_origin": ORIGIN,
            "deployment_token": SecretStr(AUTH[1]),
            "deployment_requests_per_minute": 120,
            "private_accounts_enabled": True,
            "tenant_workspaces_enabled": True,
            **overrides,
        }
    )


def tenant_rag(path: Path):
    return create_rag_service(
        database_path=path,
        embedding_model=TenantTestEmbedding(),
        language_model=TenantTestModel(),
    )


def credentials(email):
    return {"email": email, "password": PASSWORD}


def login(client, email, *, register=True):
    if register:
        response = client.post(
            "/api/v1/accounts/register", headers=HEADERS, json=credentials(email)
        )
        assert response.status_code == 201, response.text
    response = client.post(
        "/api/v1/accounts/login", headers=HEADERS, json=credentials(email)
    )
    assert response.status_code == 200, response.text
    account = response.json()["id"]
    context = client.get("/api/v1/workspace/context")
    assert context.json() == {"isolated": True, "account_id": account}
    assert context.headers["cache-control"] == "no-store"
    client.headers[WORKSPACE] = account
    return account


def test_configuration_cannot_enable_tenants_without_private_accounts(tmp_path):
    for overrides in (
        {"environment": "development"},
        {"private_accounts_enabled": False},
    ):
        with pytest.raises(ValidationError):
            settings(tmp_path, **overrides)
    with pytest.raises(ValueError, match="shared RAG factory"):
        create_app(settings(tmp_path), rag_factory=lambda: tenant_rag(tmp_path))


def test_owner_alone_has_no_workspace_access(tmp_path):
    app = create_app(settings(tmp_path), tenant_rag_factory=tenant_rag)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/accounts").status_code == 401
        client.auth = AUTH
        assert client.get("/accounts").status_code == 200
        assert (
            client.get("/", follow_redirects=False).headers["location"] == "/accounts"
        )
        for path in (
            "/api/v1/workspace/context",
            "/api/v1/documents",
            "/api/v1/conversations",
            "/api/v1/chat/capabilities",
            "/workspace.js",
            "/answer-content.js",
            "/answer-pdf.js",
            "/answer-office.js",
        ):
            assert client.get(path).status_code == 401
        for path in (
            "documents",
            "search",
            "ask",
            "ask/stream",
            "chat",
            "chat/stream",
            "vision",
        ):
            response = client.post("/api/v1/" + path, headers=HEADERS, json={})
            assert response.status_code == 401, (path, response.text)
        for path in ("conversations", "research-library"):
            assert client.delete("/api/v1/" + path, headers=HEADERS).status_code == 401
        assert not (tmp_path / "tenants").exists()


def test_account_memory_research_and_session_isolation(tmp_path):
    app = create_app(settings(tmp_path), tenant_rag_factory=tenant_rag)
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        a.auth = b.auth = AUTH
        aid = login(a, "a@example.test")
        bid = login(b, "b@example.test")
        assert aid != bid
        assert a.get("/", follow_redirects=False).status_code == 200
        assert a.get("/workspace-session.js").status_code == 200
        for path, identifier in (
            ("/answer-content.js", "NexusAnswerContent"),
            ("/answer-pdf.js", "NexusAnswerPDF"),
            ("/answer-office.js", "NexusAnswerOffice"),
        ):
            script = a.get(path)
            assert script.status_code == 200
            assert script.headers["cache-control"] == "no-store"
            assert script.headers["content-type"].startswith("application/javascript")
            assert identifier in script.text

        # A client-supplied capability no longer selects storage.
        forged = str(uuid4())
        for client in (a, b):
            client.headers["X-NexusAI-Memory"] = forged
            client.headers["X-NexusAI-Research"] = forged

        path = "/api/v1/conversations"
        response = a.post(
            path, headers=HEADERS, json={"title": "Account A private chat"}
        )
        assert response.status_code == 201, response.text
        cid = response.json()["id"]
        assert b.get(path).json() == []
        assert b.get(f"{path}/{cid}").status_code == 404
        assert (
            b.patch(
                f"{path}/{cid}", headers=HEADERS, json={"title": "changed"}
            ).status_code
            == 404
        )
        assert b.delete(f"{path}/{cid}", headers=HEADERS).status_code == 404

        def store(account):
            return SQLiteResearchStore(
                tmp_path / "tenants" / account / "database" / "research.sqlite3",
                sha256(account.encode()).hexdigest(),
            )

        saved = store(aid)
        saved.save("private research", "{}", "test", (1.0, 0.0))
        assert store(bid).search("test", (1.0, 0.0)) == ()
        assert b.delete("/api/v1/research-library", headers=HEADERS).status_code == 204
        assert len(saved.search("test", (1.0, 0.0))) == 1
        assert b.delete(path, headers=HEADERS).status_code == 200
        assert (
            a.get(f"{path}/{cid}").json()["summary"]["title"]
            == "Account A private chat"
        )

        # B presenting A's id cannot select A's workspace.
        rejected = b.get(path, headers={WORKSPACE: aid})
        assert rejected.status_code == 409
        assert rejected.headers["X-NexusAI-Workspace-Invalid"] == "1"
        assert b.get(path, headers={WORKSPACE: ""}).status_code == 409

        # Sign into B from A's browser; its old tab remains bound to A.
        response = a.post(
            "/api/v1/accounts/login",
            headers=HEADERS,
            json=credentials("b@example.test"),
        )
        assert response.status_code == 200
        assert a.get(path).status_code == 409
        assert b.get(path).status_code == 401  # previous B session rotated
        a.headers[WORKSPACE] = bid
        assert a.get(path).json() == []
        assert a.post("/api/v1/accounts/logout", headers=HEADERS).status_code == 204
        assert a.get(path).status_code == 401

        login(a, "a@example.test", register=False)
        assert a.get(f"{path}/{cid}").status_code == 200
        assert a.delete("/api/v1/research-library", headers=HEADERS).status_code == 204
        assert saved.search("test", (1.0, 0.0)) == ()
        assert not (tmp_path / "database").exists()


def test_real_document_storage_isolated_across_routes(tmp_path, monkeypatch):
    from nexusai.infrastructure.embeddings import minilm
    from nexusai.infrastructure.llms import ollama

    model_loads = []

    def offline_embedding(**kwargs):
        model_loads.append(kwargs)
        return TenantTestEmbedding()

    monkeypatch.setattr(minilm, "MiniLMEmbedder", offline_embedding)
    monkeypatch.setattr(
        ollama, "OllamaLanguageModel", lambda **kwargs: TenantTestModel()
    )
    # Legacy data stays outside account workspaces.
    legacy = tenant_rag(tmp_path / "database" / "nexusai.sqlite3")
    legacy.index_document("legacy.txt", b"Private legacy neural networks.")
    app = create_app(settings(tmp_path))
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        a.auth = b.auth = AUTH
        aid = login(a, "a@example.test")
        bid = login(b, "b@example.test")
        docs = "/api/v1/documents"
        assert a.get(docs).json()["document_count"] == 0
        assert b.get(docs).json()["document_count"] == 0

        response = a.post(
            docs,
            params={"filename": "private-a.txt"},
            content=b"Neural networks train using data.",
            headers={**HEADERS, "Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 201, response.text
        doc_id = response.json()["document"]["document_id"]
        assert b.get(docs).json()["document_count"] == 0
        response = b.post(
            docs,
            params={"filename": "private-b.txt"},
            content=b"Rice production requires irrigation.",
            headers={**HEADERS, "Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 201, response.text
        assert model_loads == [{"device": "cpu"}]
        b_doc_id = response.json()["document"]["document_id"]
        for client, own_id in ((a, doc_id), (b, b_doc_id)):
            records = client.get(docs).json()["documents"]
            assert [record["document"]["document_id"] for record in records] == [own_id]
            search = client.post(
                "/api/v1/search", headers=HEADERS, json={"query": "documents"}
            )
            assert search.status_code == 200
            assert {
                hit["document"]["document_id"] for hit in search.json()["hits"]
            } == {own_id}

        payload = {"query": "neural networks", "document_id": doc_id}
        own = a.post("/api/v1/search", headers=HEADERS, json=payload)
        assert own.status_code == 200 and own.json()["result_count"] > 0
        own_answer = a.post(
            "/api/v1/ask",
            headers=HEADERS,
            json={
                "question": "Explain neural networks",
                "document_id": doc_id,
            },
        )
        assert own_answer.status_code == 200 and own_answer.json()["answered"]
        assert own_answer.json()["citations"][0]["document_id"] == doc_id
        other = b.post("/api/v1/search", headers=HEADERS, json=payload)
        assert other.status_code == 200 and other.json()["result_count"] == 0
        for endpoint in ("ask", "chat"):
            question = {"question": "Explain neural networks", "document_id": doc_id}
            if endpoint == "chat":
                question["mode"] = "documents"
            other = b.post("/api/v1/" + endpoint, headers=HEADERS, json=question)
            assert other.status_code == 200, other.text
            assert other.json()["citation_count"] == 0
            assert not other.json()["answered"]
        stream = b.post(
            "/api/v1/ask/stream",
            headers=HEADERS,
            json={
                "question": "Explain neural networks",
                "document_id": doc_id,
            },
        )
        assert stream.status_code == 200
        assert "private-a.txt" not in stream.text
        assert doc_id not in stream.text
        assert (tmp_path / "tenants" / aid / "database" / "nexusai.sqlite3").is_file()
        assert (tmp_path / "tenants" / bid / "database" / "nexusai.sqlite3").is_file()
        assert legacy.knowledge.list_documents()[0].document.filename == "legacy.txt"
