"""Offline tests for local embedding inference and orchestration."""

import json
from hashlib import sha256
from uuid import uuid4

import numpy as np
import pytest

from nexusai.application.services.document_embedding import (
    DocumentEmbeddingService,
)
from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.infrastructure.embeddings import minilm


class FakeModel:
    """Deterministic neural model substitute for offline tests."""

    max_seq_length = 256

    def __init__(self, *args, **kwargs):
        self.options = kwargs

    def get_embedding_dimension(self):
        return 384

    def tokenizer(self, text, **kwargs):
        return {
            "input_ids": list(range(len(text.split()) + 2)),
        }

    def encode(self, texts, **kwargs):
        vectors = np.zeros(
            (len(texts), 384),
            dtype=np.float32,
        )

        vectors[:, 0] = 1.0

        return vectors


@pytest.fixture
def model_files(tmp_path, monkeypatch):
    folder = tmp_path / "model"
    folder.mkdir()

    entries = {}

    for filename in minilm.REQUIRED_FILES:
        path = folder / filename
        path.parent.mkdir(parents=True, exist_ok=True)

        content = filename.encode()
        path.write_bytes(content)

        entries[filename] = {
            "size_bytes": len(content),
            "sha256": sha256(content).hexdigest(),
        }

    manifest = {
        "model_id": minilm.MODEL_ID,
        "revision": minilm.MODEL_REVISION,
        "embedding_dimension": 384,
        "max_sequence_length": 256,
        "weights_format": "safetensors",
        "files": entries,
    }

    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps(manifest))

    monkeypatch.setattr(
        minilm,
        "EXPECTED_WEIGHTS_HASH",
        entries["model.safetensors"]["sha256"],
    )

    monkeypatch.setattr(
        minilm,
        "SentenceTransformer",
        FakeModel,
    )

    return folder, lock


@pytest.fixture
def embedder(model_files):
    folder, lock = model_files

    return minilm.MiniLMEmbedder(
        model_directory=folder,
        lock_path=lock,
    )


@pytest.fixture
def chunk():
    return DocumentChunk(
        document_id=uuid4(),
        page_number=1,
        chunk_number=1,
        start_offset=0,
        text="Artificial intelligence",
    )


def test_verified_model_files(model_files):
    folder, lock = model_files

    minilm.verify_model_files(folder, lock)


@pytest.mark.parametrize(
    "case",
    [
        "missing_file",
        "changed_size",
        "changed_content",
        "wrong_revision",
        "wrong_hash",
        "missing_manifest",
        "invalid_json",
        "unexpected_file",
    ],
)
def test_model_integrity_failure(model_files, case):
    folder, lock = model_files
    manifest = json.loads(lock.read_text())
    config = folder / "config.json"

    if case == "missing_file":
        config.unlink()

    elif case == "changed_size":
        config.write_bytes(b"changed")

    elif case == "changed_content":
        config.write_bytes(b"x" * config.stat().st_size)

    elif case == "wrong_revision":
        manifest["revision"] = "wrong"
        lock.write_text(json.dumps(manifest))

    elif case == "wrong_hash":
        manifest["files"]["model.safetensors"]["sha256"] = "0" * 64
        lock.write_text(json.dumps(manifest))

    elif case == "missing_manifest":
        lock.unlink()

    elif case == "invalid_json":
        lock.write_text("invalid json")

    else:
        manifest["files"]["unexpected.py"] = {}
        lock.write_text(json.dumps(manifest))

    with pytest.raises(ModelUnavailableError):
        minilm.verify_model_files(folder, lock)


def test_default_model_directory():
    path = minilm.default_model_directory()

    assert path.name == minilm.MODEL_REVISION
    assert path.is_absolute()


def test_default_model_loading(model_files, monkeypatch):
    folder, lock = model_files

    monkeypatch.setattr(
        minilm,
        "default_model_directory",
        lambda: folder,
    )

    model = minilm.MiniLMEmbedder(lock_path=lock)

    assert model.dimension == 384


@pytest.mark.parametrize("device", ["cpu", "mps"])
def test_device_selection(model_files, device):
    folder, lock = model_files

    model = minilm.MiniLMEmbedder(
        model_directory=folder,
        lock_path=lock,
        device=device,
    )

    assert model._model.options["device"] == device
    assert model._model.options["local_files_only"] is True
    assert model._model.options["trust_remote_code"] is False


def test_invalid_device(model_files):
    folder, lock = model_files

    with pytest.raises(ConfigurationError):
        minilm.MiniLMEmbedder(
            model_directory=folder,
            lock_path=lock,
            device="invalid",
        )


@pytest.mark.parametrize(
    "batch_size",
    [0, -1, True, 1.5, None],
)
def test_invalid_batch_size(model_files, batch_size):
    folder, lock = model_files

    with pytest.raises(ConfigurationError):
        minilm.MiniLMEmbedder(
            model_directory=folder,
            lock_path=lock,
            batch_size=batch_size,
        )


def test_model_loading_failure(model_files, monkeypatch):
    folder, lock = model_files

    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic model loading failure")

    monkeypatch.setattr(minilm, "SentenceTransformer", fail)

    with pytest.raises(ModelUnavailableError):
        minilm.MiniLMEmbedder(
            model_directory=folder,
            lock_path=lock,
        )


@pytest.mark.parametrize("field", ["dimension", "sequence"])
def test_invalid_model_characteristics(
    model_files,
    monkeypatch,
    field,
):
    folder, lock = model_files

    if field == "dimension":
        monkeypatch.setattr(
            FakeModel,
            "get_embedding_dimension",
            lambda self: 128,
        )
    else:
        monkeypatch.setattr(
            FakeModel,
            "max_seq_length",
            512,
        )

    with pytest.raises(ModelUnavailableError):
        minilm.MiniLMEmbedder(
            model_directory=folder,
            lock_path=lock,
        )


def test_batch_encoding(embedder):
    vectors = embedder.encode(("AI", "Machine learning"))

    assert len(vectors) == 2
    assert len(vectors[0]) == 384
    assert vectors[0][0] == 1.0
    assert all(isinstance(value, float) for value in vectors[0])


def test_empty_batch(embedder):
    assert embedder.encode(()) == ()


@pytest.mark.parametrize(
    "value",
    [None, "text", ["text"], ("",), (" ",), (123,)],
)
def test_invalid_embedding_input(embedder, value):
    with pytest.raises(InvalidInputError):
        embedder.encode(value)


def test_token_limit_exceeded(embedder):
    with pytest.raises(InvalidInputError):
        embedder.encode(("word " * 300,))


def test_exact_token_limit(embedder):
    assert len(embedder.encode(("word " * 254,))[0]) == 384


@pytest.mark.parametrize(
    "vectors",
    [
        np.zeros((1, 383)),
        np.zeros((2, 384)),
        np.full((1, 384), np.nan),
        np.zeros((1, 384)),
        np.ones((1, 384)),
    ],
)
def test_invalid_neural_output(
    embedder,
    monkeypatch,
    vectors,
):
    monkeypatch.setattr(
        FakeModel,
        "encode",
        lambda *args, **kwargs: vectors,
    )

    with pytest.raises(ModelUnavailableError):
        embedder.encode(("hello",))


def test_inference_failure(embedder, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic inference failure")

    monkeypatch.setattr(FakeModel, "encode", fail)

    with pytest.raises(ModelUnavailableError):
        embedder.encode(("hello",))


def test_chunk_embedding(embedder, chunk):
    service = DocumentEmbeddingService(model=embedder)
    result = service.embed_chunks((chunk,))

    assert result.vector_count == 1
    assert result.dimension == 384
    assert result.chunks[0].chunk is chunk
    assert result.chunks[0].model_key == embedder.model_key
    assert result.elapsed_ms >= 0


def test_query_embedding(embedder):
    service = DocumentEmbeddingService(model=embedder)

    vector = service.embed_query("What is artificial intelligence?")

    assert len(vector) == 384


def test_empty_chunks(embedder):
    service = DocumentEmbeddingService(model=embedder)

    assert service.embed_chunks(()).vector_count == 0


@pytest.mark.parametrize("query", ["", " ", None, 123])
def test_invalid_query(embedder, query):
    service = DocumentEmbeddingService(model=embedder)

    with pytest.raises(InvalidInputError):
        service.embed_query(query)


def test_invalid_chunk_collection(embedder, chunk):
    service = DocumentEmbeddingService(model=embedder)

    with pytest.raises(InvalidInputError):
        service.embed_chunks([chunk])


def test_invalid_chunk_object(embedder):
    service = DocumentEmbeddingService(model=embedder)

    with pytest.raises(InvalidInputError):
        service.embed_chunks((None,))


def test_duplicate_chunks(embedder, chunk):
    service = DocumentEmbeddingService(model=embedder)

    with pytest.raises(InvalidInputError):
        service.embed_chunks((chunk, chunk))


@pytest.mark.parametrize(
    "output",
    [
        [],
        (),
        ((1.0,),),
        ([1.0, 0.0],),
        ((1, 0.0),),
        ((float("inf"), 0.0),),
        ((0.0, 0.0),),
    ],
)
def test_embedding_provider_contract(output):
    class InvalidProvider:
        dimension = 2
        model_key = "synthetic-model"

        def encode(self, texts):
            return output

    service = DocumentEmbeddingService(
        model=InvalidProvider(),
    )

    with pytest.raises(ModelUnavailableError):
        service.embed_query("hello")
