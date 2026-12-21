"""Tests for persistent knowledge and index restoration."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from struct import pack
from uuid import uuid4

import pytest

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    StorageError,
)
from nexusai.domain.entities.document import Document
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.infrastructure.repositories.knowledge_store import (
    SQLiteKnowledgeStore,
)

MODEL_KEY = "test-model@v1"


def make_record(
    document,
    *,
    number=1,
    vector=(1.0, 0.0, 0.0),
):
    return EmbeddedChunk(
        chunk=DocumentChunk(
            document_id=document.document_id,
            page_number=1,
            chunk_number=number,
            start_offset=0,
            text=f"Document content {number}",
        ),
        model_key=MODEL_KEY,
        vector=vector,
    )


@pytest.fixture
def database(tmp_path):
    return tmp_path / "knowledge.sqlite3"


@pytest.fixture
def store(database):
    return SQLiteKnowledgeStore(
        database,
        model_key=MODEL_KEY,
        dimension=3,
    )


@pytest.fixture
def document():
    return Document.from_bytes(
        "research.txt",
        b"Document content 1",
    )


@pytest.fixture
def populated(store, document):
    store.save_document(
        document,
        (make_record(document),),
    )

    return document


def execute_sql(database, statement, parameters=()):
    with closing(sqlite3.connect(database)) as connection:
        with connection:
            connection.execute(statement, parameters)


def test_empty_database(store):
    snapshot = store.load_snapshot()

    assert snapshot.document_count == 0
    assert snapshot.vector_count == 0


def test_database_permissions(store, database):
    assert database.exists()
    assert database.stat().st_mode & 0o077 == 0


def test_save_and_restore(store, document):
    record = make_record(document)

    store.save_document(document, (record,))

    snapshot = store.load_snapshot()

    assert snapshot.documents == (document,)
    assert snapshot.chunks == (record,)
    assert snapshot.document_count == 1
    assert snapshot.vector_count == 1


def test_multiple_documents(store):
    first = Document.from_bytes("first.txt", b"first")
    second = Document.from_bytes("second.txt", b"second")

    store.save_document(first, (make_record(first),))

    store.save_document(
        second,
        (make_record(second, vector=(0.0, 1.0, 0.0)),),
    )

    snapshot = store.load_snapshot()

    assert snapshot.document_count == 2
    assert snapshot.vector_count == 2


def test_restart_reconstruction(database, store, populated):
    reopened = SQLiteKnowledgeStore(
        database,
        model_key=MODEL_KEY,
        dimension=3,
    )

    index = reopened.rebuild_index()

    assert index.count == 1

    hit = index.search(
        (1.0, 0.0, 0.0),
        top_k=1,
    )[0]

    assert hit.chunk.document_id == populated.document_id
    assert hit.score == pytest.approx(1.0)


def test_empty_index_reconstruction(store):
    assert store.rebuild_index().count == 0


def test_multiple_chunks(store, document):
    records = tuple(make_record(document, number=number) for number in range(1, 4))

    store.save_document(document, records)

    assert store.load_snapshot().chunks == records
    assert store.rebuild_index().count == 3


def test_duplicate_document(store, populated):
    with pytest.raises(InvalidInputError):
        store.save_document(
            populated,
            (make_record(populated),),
        )

    assert store.load_snapshot().document_count == 1


def test_duplicate_content(store, populated):
    duplicate = Document.from_bytes(
        "different.txt",
        b"Document content 1",
    )

    assert duplicate.document_id != populated.document_id
    assert duplicate.sha256 == populated.sha256

    with pytest.raises(InvalidInputError):
        store.save_document(
            duplicate,
            (make_record(duplicate),),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("dimension", 0),
        ("dimension", True),
        ("dimension", 1.5),
        ("max_vectors", -1),
        ("model_key", ""),
        ("model_key", None),
    ],
)
def test_invalid_configuration(database, field, value):
    configuration = {
        "model_key": MODEL_KEY,
        "dimension": 3,
        "max_vectors": 100,
    }

    configuration[field] = value

    with pytest.raises(ConfigurationError):
        SQLiteKnowledgeStore(
            database,
            **configuration,
        )


def test_model_mismatch(database, store):
    with pytest.raises(ConfigurationError):
        SQLiteKnowledgeStore(
            database,
            model_key="different-model",
            dimension=3,
        )


def test_dimension_mismatch(database, store):
    with pytest.raises(ConfigurationError):
        SQLiteKnowledgeStore(
            database,
            model_key=MODEL_KEY,
            dimension=384,
        )


def test_schema_version_mismatch(database, store):
    execute_sql(
        database,
        "UPDATE knowledge_config SET schema_version = 99",
    )

    with pytest.raises(ConfigurationError):
        SQLiteKnowledgeStore(
            database,
            model_key=MODEL_KEY,
            dimension=3,
        )


def test_invalid_document(store):
    with pytest.raises(InvalidInputError):
        store.save_document(None, ())


@pytest.mark.parametrize("chunks", [(), [], None])
def test_invalid_chunk_collection(store, document, chunks):
    with pytest.raises(InvalidInputError):
        store.save_document(document, chunks)


def test_invalid_embedded_object(store, document):
    with pytest.raises(InvalidInputError):
        store.save_document(document, (None,))


def test_invalid_source_chunk(store, document):
    record = replace(make_record(document), chunk=None)

    with pytest.raises(InvalidInputError):
        store.save_document(document, (record,))


def test_invalid_document_provenance(store, document):
    record = make_record(document)

    invalid = replace(
        record,
        chunk=replace(record.chunk, document_id=uuid4()),
    )

    with pytest.raises(InvalidInputError):
        store.save_document(document, (invalid,))


def test_invalid_chunk_sequence(store, document):
    with pytest.raises(InvalidInputError):
        store.save_document(
            document,
            (make_record(document, number=2),),
        )


def test_invalid_text_page(store, document):
    record = make_record(document)

    invalid = replace(
        record,
        chunk=replace(record.chunk, page_number=2),
    )

    with pytest.raises(InvalidInputError):
        store.save_document(document, (invalid,))


def test_wrong_embedding_model(store, document):
    record = replace(
        make_record(document),
        model_key="wrong-model",
    )

    with pytest.raises(InvalidInputError):
        store.save_document(document, (record,))


@pytest.mark.parametrize(
    "vector",
    [
        None,
        (1.0, 0.0),
        (1, 0.0, 0.0),
        (float("nan"), 0.0, 0.0),
        (float("inf"), 0.0, 0.0),
        (0.0, 0.0, 0.0),
    ],
)
def test_invalid_vectors(store, document, vector):
    record = make_record(document, vector=vector)

    with pytest.raises(InvalidInputError):
        store.save_document(document, (record,))

    assert store.load_snapshot().document_count == 0


def test_capacity_limit(database, document):
    store = SQLiteKnowledgeStore(
        database,
        model_key=MODEL_KEY,
        dimension=3,
        max_vectors=1,
    )

    with pytest.raises(StorageError):
        store.save_document(
            document,
            (
                make_record(document, number=1),
                make_record(document, number=2),
            ),
        )

    assert store.load_snapshot().document_count == 0


def test_transaction_rollback(database, store, document):
    execute_sql(
        database,
        """
        CREATE TRIGGER fail_insert
        BEFORE INSERT ON chunks
        BEGIN
            SELECT RAISE(ABORT, 'Synthetic storage failure');
        END
        """,
    )

    with pytest.raises(StorageError):
        store.save_document(
            document,
            (make_record(document),),
        )

    snapshot = store.load_snapshot()

    assert snapshot.document_count == 0
    assert snapshot.vector_count == 0


@pytest.mark.parametrize(
    ("statement", "parameters"),
    [
        (
            "UPDATE documents SET filename = ?",
            ("modified.txt",),
        ),
        (
            "UPDATE documents SET chunk_count = 2",
            (),
        ),
        (
            "UPDATE documents SET chunk_count = 0",
            (),
        ),
        (
            "UPDATE chunks SET text = ?",
            ("Modified text",),
        ),
        (
            "UPDATE chunks SET chunk_number = 9",
            (),
        ),
        (
            "UPDATE chunks SET vector = ?",
            (b"invalid",),
        ),
        (
            "UPDATE chunks SET vector_sha256 = ?",
            ("0" * 64,),
        ),
        (
            "DELETE FROM chunks",
            (),
        ),
    ],
)
def test_corrupted_storage(
    database,
    store,
    populated,
    statement,
    parameters,
):
    execute_sql(database, statement, parameters)

    with pytest.raises(StorageError):
        store.load_snapshot()


def test_invalid_vector_with_matching_hash(
    database,
    store,
    populated,
):
    blob = pack("<3f", 0.0, 0.0, 0.0)

    execute_sql(
        database,
        "UPDATE chunks SET vector = ?, vector_sha256 = ?",
        (blob, sha256(blob).hexdigest()),
    )

    with pytest.raises(StorageError):
        store.load_snapshot()


def test_corrupted_database_file(database):
    database.write_bytes(b"This is not a database.")

    with pytest.raises(StorageError):
        SQLiteKnowledgeStore(
            database,
            model_key=MODEL_KEY,
            dimension=3,
        )
