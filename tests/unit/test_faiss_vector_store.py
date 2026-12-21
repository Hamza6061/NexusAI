"""Tests using the native FAISS CPU index."""

from dataclasses import replace
from uuid import uuid4

import pytest

from nexusai.application.services.document_embedding import (
    DocumentEmbeddingService,
)
from nexusai.application.services.semantic_retrieval import (
    SemanticRetrievalService,
)
from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    StorageError,
)
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.infrastructure.vectorstores.faiss_store import (
    FaissVectorStore,
)

MODEL_KEY = "synthetic-model@v1"


def embedded(
    vector,
    *,
    document_id=None,
    page_number=1,
    text="Document content",
    model_key=MODEL_KEY,
):
    chunk = DocumentChunk(
        document_id=document_id or uuid4(),
        page_number=page_number,
        chunk_number=1,
        start_offset=0,
        text=text,
    )

    return EmbeddedChunk(
        chunk=chunk,
        model_key=model_key,
        vector=vector,
    )


@pytest.fixture
def store():
    return FaissVectorStore(
        dimension=3,
        model_key=MODEL_KEY,
    )


def test_empty_index(store):
    assert store.count == 0
    assert store.search((1.0, 0.0, 0.0)) == ()


def test_empty_insert(store):
    store.add(())
    assert store.count == 0


def test_index_metadata(store):
    assert store.dimension == 3
    assert store.model_key == MODEL_KEY


def test_exact_similarity_ranking(store):
    first = embedded((1.0, 0.0, 0.0))
    second = embedded((0.8, 0.6, 0.0))
    third = embedded((0.0, 0.0, 1.0))
    fourth = embedded((-1.0, 0.0, 0.0))

    store.add((third, fourth, second, first))

    hits = store.search(
        (1.0, 0.0, 0.0),
        top_k=4,
    )

    assert [hit.chunk for hit in hits] == [
        first.chunk,
        second.chunk,
        third.chunk,
        fourth.chunk,
    ]

    assert [hit.score for hit in hits] == pytest.approx([1.0, 0.8, 0.0, -1.0])

    assert store.count == 4


def test_top_k(store):
    store.add(
        (
            embedded((1.0, 0.0, 0.0)),
            embedded((0.0, 1.0, 0.0)),
        )
    )

    assert len(store.search((1.0, 0.0, 0.0), top_k=1)) == 1
    assert len(store.search((1.0, 0.0, 0.0), top_k=100)) == 2


def test_multiple_insertions(store):
    store.add((embedded((1.0, 0.0, 0.0)),))
    store.add((embedded((0.0, 1.0, 0.0)),))

    assert store.count == 2


def test_document_filter(store):
    document_id = uuid4()

    unrelated = embedded(
        (1.0, 0.0, 0.0),
    )

    wanted = embedded(
        (0.0, 1.0, 0.0),
        document_id=document_id,
    )

    store.add((unrelated, wanted))

    hits = store.search(
        (1.0, 0.0, 0.0),
        document_id=document_id,
        top_k=1,
    )

    assert len(hits) == 1
    assert hits[0].chunk == wanted.chunk


def test_page_filter(store):
    document_id = uuid4()

    first = embedded(
        (1.0, 0.0, 0.0),
        document_id=document_id,
        page_number=1,
    )

    second = embedded(
        (0.0, 1.0, 0.0),
        document_id=document_id,
        page_number=2,
    )

    store.add((first, second))

    hits = store.search(
        (1.0, 0.0, 0.0),
        document_id=document_id,
        page_number=2,
    )

    assert len(hits) == 1
    assert hits[0].chunk.page_number == 2


def test_page_only_filter(store):
    store.add(
        (
            embedded((1.0, 0.0, 0.0), page_number=1),
            embedded((0.0, 1.0, 0.0), page_number=2),
        )
    )

    hits = store.search(
        (1.0, 0.0, 0.0),
        page_number=2,
    )

    assert len(hits) == 1
    assert hits[0].chunk.page_number == 2


def test_no_filter_match(store):
    store.add((embedded((1.0, 0.0, 0.0)),))

    assert (
        store.search(
            (1.0, 0.0, 0.0),
            document_id=uuid4(),
        )
        == ()
    )


@pytest.mark.parametrize(
    "vector",
    [
        None,
        [1.0, 0.0, 0.0],
        (1.0, 0.0),
        (1, 0.0, 0.0),
        (float("nan"), 0.0, 0.0),
        (float("inf"), 0.0, 0.0),
        (0.0, 0.0, 0.0),
        (2.0, 0.0, 0.0),
    ],
)
def test_invalid_query_vectors(store, vector):
    with pytest.raises(InvalidInputError):
        store.search(vector)


def test_invalid_insert_vector(store):
    with pytest.raises(InvalidInputError):
        store.add((embedded((0.0, 0.0, 0.0)),))

    assert store.count == 0


def test_batch_validation_precedes_insertion(store):
    valid = embedded((1.0, 0.0, 0.0))
    invalid = embedded((0.0, 0.0, 0.0))

    with pytest.raises(InvalidInputError):
        store.add((valid, invalid))

    assert store.count == 0


@pytest.mark.parametrize(
    "top_k",
    [0, -1, True, False, 1.5, "5", None],
)
def test_invalid_retrieval_limit(store, top_k):
    with pytest.raises(InvalidInputError):
        store.search(
            (1.0, 0.0, 0.0),
            top_k=top_k,
        )


def test_invalid_document_filter(store):
    with pytest.raises(InvalidInputError):
        store.search(
            (1.0, 0.0, 0.0),
            document_id="invalid",
        )


def test_invalid_page_filter(store):
    with pytest.raises(InvalidInputError):
        store.search(
            (1.0, 0.0, 0.0),
            page_number=0,
        )


def test_duplicate_existing_chunk(store):
    item = embedded((1.0, 0.0, 0.0))
    store.add((item,))

    with pytest.raises(InvalidInputError):
        store.add((item,))

    assert store.count == 1


def test_duplicate_within_batch(store):
    item = embedded((1.0, 0.0, 0.0))

    with pytest.raises(InvalidInputError):
        store.add((item, item))

    assert store.count == 0


def test_incompatible_model(store):
    item = embedded(
        (1.0, 0.0, 0.0),
        model_key="different-model",
    )

    with pytest.raises(InvalidInputError):
        store.add((item,))


def test_invalid_embedding_collection(store):
    with pytest.raises(InvalidInputError):
        store.add([])


def test_invalid_embedding_object(store):
    with pytest.raises(InvalidInputError):
        store.add((None,))


def test_invalid_source_chunk(store):
    item = embedded((1.0, 0.0, 0.0))

    with pytest.raises(InvalidInputError):
        store.add((replace(item, chunk=None),))


def test_vector_capacity():
    store = FaissVectorStore(
        dimension=3,
        model_key=MODEL_KEY,
        max_vectors=1,
    )

    store.add((embedded((1.0, 0.0, 0.0)),))

    with pytest.raises(StorageError):
        store.add((embedded((0.0, 1.0, 0.0)),))

    assert store.count == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("dimension", 0),
        ("dimension", True),
        ("dimension", -1),
        ("dimension", 1.5),
        ("max_vectors", 0),
        ("max_vectors", False),
        ("model_key", ""),
        ("model_key", " "),
        ("model_key", None),
    ],
)
def test_invalid_configuration(field, value):
    configuration = {
        "dimension": 3,
        "model_key": MODEL_KEY,
        "max_vectors": 100,
    }

    configuration[field] = value

    with pytest.raises(ConfigurationError):
        FaissVectorStore(**configuration)


class QueryModel:
    dimension = 3
    model_key = MODEL_KEY

    def encode(self, texts):
        return tuple((1.0, 0.0, 0.0) for _ in texts)


def test_retrieval_service(store):
    record = embedded((1.0, 0.0, 0.0))
    store.add((record,))

    service = SemanticRetrievalService(
        embedding_service=DocumentEmbeddingService(
            model=QueryModel(),
        ),
        vector_store=store,
    )

    result = service.search(
        "Find relevant content",
        top_k=1,
    )

    assert result.result_count == 1
    assert result.hits[0].chunk == record.chunk
    assert result.elapsed_ms >= 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model_key", "different-model"),
        ("dimension", 128),
    ],
)
def test_incompatible_retrieval_model(store, field, value):
    model = QueryModel()
    setattr(model, field, value)

    with pytest.raises(ConfigurationError):
        SemanticRetrievalService(
            embedding_service=DocumentEmbeddingService(model),
            vector_store=store,
        )
