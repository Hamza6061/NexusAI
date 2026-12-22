"""Integration tests for persistent document intelligence."""

import sqlite3
from contextlib import closing
from hashlib import sha256
from uuid import uuid4

import pytest

from nexusai.bootstrap import create_document_intelligence_service
from nexusai.core.exceptions import (
    DocumentNotFoundError,
    InvalidInputError,
    ModelUnavailableError,
    StorageError,
)
from nexusai.infrastructure.repositories.knowledge_store import (
    SQLiteKnowledgeStore,
)


class CountingModel:
    """Deterministic embedding provider for offline integration tests."""

    dimension = 3
    model_key = "integration-model@v1"

    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.extend(texts)

        return tuple(
            (0.0, 1.0, 0.0) if "rice" in text.lower() else (1.0, 0.0, 0.0)
            for text in texts
        )


@pytest.fixture
def database(tmp_path):
    return tmp_path / "knowledge.sqlite3"


@pytest.fixture
def model():
    return CountingModel()


@pytest.fixture
def service(database, model):
    return create_document_intelligence_service(
        database_path=database,
        model=model,
    )


@pytest.fixture
def repository(database):
    return SQLiteKnowledgeStore(
        database,
        model_key=CountingModel.model_key,
        dimension=CountingModel.dimension,
    )


def test_complete_document_indexing(service, repository):
    result = service.index_document(
        "ai.txt",
        b"Neural networks learn through training.",
    )

    assert result.reused is False
    assert result.chunk_count == 1
    assert result.elapsed_ms >= 0

    snapshot = repository.load_snapshot()

    assert snapshot.document_count == 1
    assert snapshot.vector_count == 1

    assert snapshot.documents[0] == result.document


def test_duplicate_reuses_original_document(service, model):
    content = b"Neural networks learn through training."

    first = service.index_document("original.txt", content)
    calls = len(model.calls)

    second = service.index_document("duplicate.txt", content)

    assert first.reused is False
    assert second.reused is True
    assert second.document == first.document
    assert second.chunk_count == first.chunk_count
    assert second.document.filename == "original.txt"
    assert len(model.calls) == calls


def test_duplicate_skips_extraction(
    service,
    monkeypatch,
):
    content = b"Artificial intelligence"

    service.index_document("original.txt", content)

    def fail(*args, **kwargs):
        raise AssertionError("Duplicate should not be extracted.")

    monkeypatch.setattr(
        type(service._ingestion),
        "extract_validated",
        fail,
    )

    assert service.index_document(
        "duplicate.txt",
        content,
    ).reused


def test_duplicate_still_validates_filename(service):
    content = b"Artificial intelligence"

    service.index_document("original.txt", content)

    with pytest.raises(InvalidInputError):
        service.index_document("../unsafe.txt", content)


def test_multi_document_retrieval(service):
    service.index_document(
        "ai.txt",
        b"Neural networks and machine learning",
    )

    service.index_document(
        "agriculture.txt",
        b"Rice cultivation requires irrigation.",
    )

    result = service.search("Rice farming", top_k=1)

    assert result.result_count == 1
    assert result.hits[0].document.filename == "agriculture.txt"
    assert result.hits[0].chunk.page_number == 1
    assert result.hits[0].score == pytest.approx(1.0)
    assert result.elapsed_ms >= 0


def test_document_filter(service):
    first = service.index_document(
        "ai.txt",
        b"Neural networks",
    )

    service.index_document(
        "farm.txt",
        b"Rice cultivation",
    )

    result = service.search(
        "Rice",
        document_id=first.document.document_id,
        page_number=1,
    )

    assert result.result_count == 1
    assert result.hits[0].document == first.document


def test_empty_knowledge_search(service):
    result = service.search("Neural networks")

    assert result.result_count == 0


def test_restart_does_not_repeat_document_embeddings(
    database,
    service,
):
    content = b"Artificial intelligence"

    original = service.index_document("ai.txt", content)

    new_model = CountingModel()

    reopened = create_document_intelligence_service(
        database_path=database,
        model=new_model,
    )

    duplicate = reopened.index_document("copy.txt", content)

    assert duplicate.reused
    assert duplicate.document == original.document
    assert not new_model.calls

    result = reopened.search("AI")

    assert result.result_count == 1
    assert new_model.calls == ["AI"]


def test_index_cached_and_invalidated(service, monkeypatch):
    rebuilds = []

    original = SQLiteKnowledgeStore.rebuild_index

    def recording_rebuild(repository):
        rebuilds.append(True)
        return original(repository)

    monkeypatch.setattr(
        SQLiteKnowledgeStore,
        "rebuild_index",
        recording_rebuild,
    )

    service.index_document("ai.txt", b"Artificial intelligence")

    service.search("AI")
    service.search("AI")

    assert len(rebuilds) == 1

    service.index_document("farm.txt", b"Rice cultivation")

    result = service.search("Rice", top_k=1)

    assert len(rebuilds) == 2
    assert result.hits[0].document.filename == "farm.txt"


def test_explicit_cache_refresh(database, service, model):
    service.index_document("ai.txt", b"Artificial intelligence")
    service.search("AI")

    another = create_document_intelligence_service(
        database_path=database,
        model=model,
    )

    another.index_document("farm.txt", b"Rice cultivation")

    service.refresh_index()

    result = service.search("Rice", top_k=1)

    assert result.hits[0].document.filename == "farm.txt"


def test_metadata_shared_across_search_hits(database, model):
    service = create_document_intelligence_service(
        database_path=database,
        model=model,
        chunk_size=20,
        chunk_overlap=5,
    )

    service.index_document(
        "research.txt",
        b"Artificial intelligence and neural networks " * 8,
    )

    result = service.search("AI", top_k=3)

    assert result.result_count == 3

    assert all(hit.document is result.hits[0].document for hit in result.hits)


def test_failed_embedding_not_persisted(
    service,
    model,
    repository,
    monkeypatch,
):
    def fail(texts):
        raise ModelUnavailableError("Synthetic failure")

    monkeypatch.setattr(model, "encode", fail)

    with pytest.raises(ModelUnavailableError):
        service.index_document("ai.txt", b"Artificial intelligence")

    assert repository.load_snapshot().document_count == 0


def test_invalid_query(service):
    with pytest.raises(InvalidInputError):
        service.search("")


def test_document_lookup(service, repository):
    result = service.index_document(
        "research.txt",
        b"Artificial intelligence",
    )

    found = repository.find_document(result.document.sha256)

    assert found is not None
    assert found.document == result.document
    assert found.chunk_count == result.chunk_count

    assert repository.get_document(result.document.document_id) == found


def test_missing_fingerprint(repository):
    digest = sha256(b"missing").hexdigest()

    assert repository.find_document(digest) is None


def test_missing_document(repository):
    with pytest.raises(DocumentNotFoundError):
        repository.get_document(uuid4())


def test_invalid_lookup_identifier(repository):
    with pytest.raises(InvalidInputError):
        repository.get_document("invalid")


@pytest.mark.parametrize(
    "fingerprint",
    [None, "", "abc"],
)
def test_invalid_fingerprint(repository, fingerprint):
    with pytest.raises(InvalidInputError):
        repository.find_document(fingerprint)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE documents SET filename = 'changed.txt'",
        "DELETE FROM chunks",
    ],
)
def test_lookup_detects_corruption(
    database,
    service,
    repository,
    statement,
):
    result = service.index_document(
        "research.txt",
        b"Artificial intelligence",
    )

    with closing(sqlite3.connect(database)) as connection:
        with connection:
            connection.execute(statement)

    with pytest.raises(StorageError):
        repository.find_document(result.document.sha256)


def test_default_model_factory(database, monkeypatch, model):
    from nexusai.infrastructure.embeddings import minilm

    monkeypatch.setattr(
        minilm,
        "MiniLMEmbedder",
        lambda **kwargs: model,
    )

    service = create_document_intelligence_service(
        database_path=database,
    )

    result = service.index_document(
        "research.txt",
        b"Machine learning",
    )

    assert result.chunk_count == 1


class IdentifierModel:
    """Deterministic embedding model for lexical retrieval tests."""

    dimension = 3
    model_key = "identifier-model@v1"

    def encode(self, texts):
        from math import sqrt

        vectors = []

        for text in texts:
            if text == "QZX-718":
                score = 1.0
            elif "QZX-718" in text:
                score = 0.76
            elif "primary" in text:
                score = 0.90
            else:
                score = 0.85

            vectors.append((score, sqrt(1.0 - score**2), 0.0))

        return tuple(vectors)


def test_hybrid_identifier_retrieval(database):
    semantic = create_document_intelligence_service(
        database_path=database,
        model=IdentifierModel(),
    )

    primary = semantic.index_document(
        "primary.txt",
        b"The primary equipment maintenance procedure.",
    )

    semantic.index_document(
        "secondary.txt",
        b"Additional equipment maintenance instructions.",
    )

    target = semantic.index_document(
        "identifier.txt",
        b"QZX-718 is the equipment identification code.",
    )

    baseline = semantic.search("QZX-718", top_k=1)

    assert baseline.hits[0].document == primary.document

    hybrid = create_document_intelligence_service(
        database_path=database,
        model=IdentifierModel(),
        hybrid_retrieval=True,
    )

    result = hybrid.search("QZX-718", top_k=1)

    assert result.result_count == 1
    assert result.hits[0].document == target.document
    assert result.hits[0].score == pytest.approx(0.76)

    filtered = hybrid.search(
        "QZX-718",
        top_k=1,
        document_id=primary.document.document_id,
        page_number=1,
    )

    assert filtered.hits[0].document == primary.document

    duplicate = hybrid.index_document(
        "copy.txt",
        b"QZX-718 is the equipment identification code.",
    )

    assert duplicate.reused
    assert duplicate.document == target.document
