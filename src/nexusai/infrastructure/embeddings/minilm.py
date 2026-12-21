"""Verified offline MiniLM embedding adapter."""

import json
from hashlib import file_digest
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.interfaces.embedding_model import EmbeddingVector

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_DIMENSION = 384
MAX_SEQUENCE_LENGTH = 256

EXPECTED_WEIGHTS_HASH = (
    "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db"
)

REQUIRED_FILES = (
    "model.safetensors",
    "config.json",
    "config_sentence_transformers.json",
    "sentence_bert_config.json",
    "modules.json",
    "1_Pooling/config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.txt",
    "README.md",
)


def default_model_directory() -> Path:
    """Return the revision-specific local model directory."""

    return (
        Path.home()
        / ".cache"
        / "nexusai"
        / "models"
        / "all-MiniLM-L6-v2"
        / MODEL_REVISION
    )


def verify_model_files(
    model_directory: Path,
    lock_path: Path,
) -> None:
    """Verify model metadata and local file fingerprints."""

    try:
        manifest = json.loads(lock_path.read_text(encoding="utf-8"))

        expected = {
            "model_id": MODEL_ID,
            "revision": MODEL_REVISION,
            "embedding_dimension": MODEL_DIMENSION,
            "max_sequence_length": MAX_SEQUENCE_LENGTH,
            "weights_format": "safetensors",
        }

        for key, value in expected.items():
            if manifest[key] != value:
                raise ValueError("Unexpected model metadata.")

        entries = manifest["files"]

        if set(entries) != set(REQUIRED_FILES):
            raise ValueError("Unexpected model file list.")

        if entries["model.safetensors"]["sha256"] != EXPECTED_WEIGHTS_HASH:
            raise ValueError("Unexpected model weights fingerprint.")

        for filename in REQUIRED_FILES:
            path = model_directory / filename
            entry = entries[filename]

            if path.stat().st_size != entry["size_bytes"]:
                raise ValueError("Model file size mismatch.")

            with path.open("rb") as file:
                digest = file_digest(
                    file,
                    "sha256",
                ).hexdigest()

            if digest != entry["sha256"]:
                raise ValueError("Model file fingerprint mismatch.")

    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ModelUnavailableError(
            "Local embedding model integrity verification failed."
        ) from error


class MiniLMEmbedder:
    """Encode text locally using a verified MiniLM model."""

    model_key = f"{MODEL_ID}@{MODEL_REVISION}"
    dimension = MODEL_DIMENSION

    def __init__(
        self,
        *,
        model_directory: Path | None = None,
        lock_path: Path = Path("configs/embedding-model-lock.json"),
        device: str = "cpu",
        batch_size: int = 32,
    ) -> None:
        """Validate configuration and load the offline model."""

        if device not in ("cpu", "mps"):
            raise ConfigurationError("Unsupported embedding device.")

        if (
            isinstance(batch_size, bool)
            or not isinstance(batch_size, int)
            or batch_size <= 0
        ):
            raise ConfigurationError("Invalid embedding batch size.")

        directory = (
            model_directory
            if model_directory is not None
            else default_model_directory()
        )

        verify_model_files(directory, lock_path)

        self._batch_size = batch_size

        try:
            self._model = SentenceTransformer(
                str(directory),
                device=device,
                local_files_only=True,
                trust_remote_code=False,
                model_kwargs={"use_safetensors": True},
            )

        except Exception as error:
            raise ModelUnavailableError(
                "Unable to load the local embedding model."
            ) from error

        if (
            self._model.get_embedding_dimension() != MODEL_DIMENSION
            or self._model.max_seq_length != MAX_SEQUENCE_LENGTH
        ):
            raise ModelUnavailableError("Embedding model characteristics do not match.")

    def encode(
        self,
        texts: tuple[str, ...],
    ) -> tuple[EmbeddingVector, ...]:
        """Generate normalised float32-derived embeddings."""

        if not isinstance(texts, tuple):
            raise InvalidInputError("Embedding input must be an immutable tuple.")

        if not texts:
            return ()

        for text in texts:
            if not isinstance(text, str) or not text.strip():
                raise InvalidInputError("Embedding input must contain meaningful text.")

        try:
            for text in texts:
                tokens = self._model.tokenizer(
                    text,
                    add_special_tokens=True,
                    truncation=False,
                    verbose=False,
                )["input_ids"]

                if len(tokens) > MAX_SEQUENCE_LENGTH:
                    raise InvalidInputError(
                        "Text exceeds the embedding model token limit."
                    )

            vectors = np.asarray(
                self._model.encode(
                    list(texts),
                    batch_size=self._batch_size,
                    normalize_embeddings=True,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                ),
                dtype=np.float32,
            )

        except InvalidInputError:
            raise

        except Exception as error:
            raise ModelUnavailableError("Local embedding inference failed.") from error

        if vectors.shape != (len(texts), self.dimension):
            raise ModelUnavailableError("Unexpected embedding vector dimensions.")

        if not np.isfinite(vectors).all():
            raise ModelUnavailableError("Embedding vectors contain non-finite values.")

        if not np.allclose(
            np.linalg.norm(vectors, axis=1),
            1.0,
            rtol=0.0,
            atol=1e-4,
        ):
            raise ModelUnavailableError("Embedding vectors are not normalised.")

        return tuple(tuple(float(value) for value in vector) for vector in vectors)
