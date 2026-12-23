"""Transactional persistent document and vector storage."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from math import hypot, isclose, isfinite
from pathlib import Path
from re import fullmatch
from struct import pack, unpack
from uuid import UUID

from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    InvalidInputError,
    NexusAIError,
    StorageError,
)
from nexusai.domain.entities.document import Document, DocumentFormat
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.embedded_chunk import EmbeddedChunk
from nexusai.domain.interfaces.embedding_model import EmbeddingVector
from nexusai.domain.interfaces.knowledge_repository import StoredDocument
from nexusai.infrastructure.vectorstores.faiss_store import (
    DEFAULT_MAX_VECTORS,
    FaissVectorStore,
)

SCHEMA_VERSION = 1

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS knowledge_config (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        schema_version INTEGER NOT NULL,
        model_key TEXT NOT NULL,
        dimension INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS documents (
        document_id TEXT PRIMARY KEY NOT NULL,
        filename TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        chunk_count INTEGER NOT NULL,
        metadata_sha256 TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chunks (
        chunk_id TEXT PRIMARY KEY NOT NULL,
        document_id TEXT NOT NULL,
        page_number INTEGER NOT NULL,
        chunk_number INTEGER NOT NULL,
        start_offset INTEGER NOT NULL,
        text TEXT NOT NULL,
        text_sha256 TEXT NOT NULL,
        vector BLOB NOT NULL,
        vector_sha256 TEXT NOT NULL,
        FOREIGN KEY (document_id)
            REFERENCES documents(document_id)
            ON DELETE CASCADE,
        UNIQUE (document_id, chunk_number)
    )
    """,
)


@dataclass(frozen=True, slots=True)
class KnowledgeSnapshot:
    """Verified persistent documents and embedded chunks."""

    documents: tuple[Document, ...]
    chunks: tuple[EmbeddedChunk, ...]

    @property
    def document_count(self) -> int:
        return len(self.documents)

    @property
    def vector_count(self) -> int:
        return len(self.chunks)


def _positive_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _document_fingerprint(
    document: Document,
    chunk_count: int,
) -> str:
    """Fingerprint persisted document metadata."""

    payload = json.dumps(
        [
            str(document.document_id),
            document.filename,
            document.size_bytes,
            document.sha256,
            document.created_at.isoformat(),
            chunk_count,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return sha256(payload.encode()).hexdigest()


class SQLiteKnowledgeStore:
    """Persistent knowledge store for one embedding model revision."""

    def __init__(
        self,
        path: Path,
        *,
        model_key: str,
        dimension: int,
        max_vectors: int = DEFAULT_MAX_VECTORS,
    ) -> None:

        if not _positive_integer(dimension):
            raise ConfigurationError("Invalid embedding dimension.")

        if not _positive_integer(max_vectors):
            raise ConfigurationError("Invalid storage capacity.")

        if not isinstance(model_key, str) or not model_key.strip():
            raise ConfigurationError("Invalid embedding model identifier.")

        self._path = path
        self._model_key = model_key
        self._dimension = dimension
        self._max_vectors = max_vectors

        try:
            path.parent.mkdir(parents=True, exist_ok=True)

            try:
                path.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                pass

        except OSError as error:
            raise StorageError("Unable to prepare the knowledge database.") from error

        self._initialise()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Manage database connections and transaction boundaries."""

        try:
            with closing(
                sqlite3.connect(
                    self._path,
                    timeout=10.0,
                    isolation_level=None,
                )
            ) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")

                with connection:
                    yield connection

        except sqlite3.Error as error:
            raise StorageError("Knowledge database operation failed.") from error

    def _check_configuration(
        self,
        connection: sqlite3.Connection,
    ) -> None:

        row = connection.execute(
            """
            SELECT schema_version, model_key, dimension
            FROM knowledge_config
            WHERE id = 1
            """
        ).fetchone()

        expected = (
            SCHEMA_VERSION,
            self._model_key,
            self._dimension,
        )

        if row is None or tuple(row) != expected:
            raise ConfigurationError("Stored knowledge configuration is incompatible.")

    def _initialise(self) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")

            for statement in SCHEMA:
                connection.execute(statement)

            connection.execute(
                """
                INSERT OR IGNORE INTO knowledge_config
                (id, schema_version, model_key, dimension)
                VALUES (1, ?, ?, ?)
                """,
                (
                    SCHEMA_VERSION,
                    self._model_key,
                    self._dimension,
                ),
            )

            self._check_configuration(connection)

    def _pack_vector(
        self,
        vector: EmbeddingVector,
    ) -> bytes:

        if not isinstance(vector, tuple) or len(vector) != self._dimension:
            raise InvalidInputError("Invalid stored vector dimensions.")

        if any(not isinstance(value, float) or not isfinite(value) for value in vector):
            raise InvalidInputError("Invalid stored vector values.")

        if not isclose(
            hypot(*vector),
            1.0,
            rel_tol=0.0,
            abs_tol=1e-4,
        ):
            raise InvalidInputError("Stored vectors must be L2 normalised.")

        return pack(f"<{self._dimension}f", *vector)

    def save_document(
        self,
        document: Document,
        chunks: tuple[EmbeddedChunk, ...],
    ) -> None:
        """Persist a complete document and its vectors atomically."""

        if not isinstance(document, Document):
            raise InvalidInputError("Invalid document metadata.")

        if not isinstance(chunks, tuple) or not chunks:
            raise InvalidInputError("Document must contain embedded chunks.")

        rows: list[tuple[object, ...]] = []

        for number, embedded in enumerate(chunks, start=1):
            if not isinstance(embedded, EmbeddedChunk):
                raise InvalidInputError("Invalid embedded chunk.")

            chunk = embedded.chunk

            if not isinstance(chunk, DocumentChunk):
                raise InvalidInputError("Invalid source chunk.")

            if (
                chunk.document_id != document.document_id
                or chunk.chunk_number != number
            ):
                raise InvalidInputError("Chunk provenance does not match the document.")

            if document.format == DocumentFormat.TEXT and chunk.page_number != 1:
                raise InvalidInputError("Invalid TXT source page.")

            if embedded.model_key != self._model_key:
                raise InvalidInputError("Incompatible embedding model.")

            vector = self._pack_vector(embedded.vector)

            rows.append(
                (
                    str(chunk.chunk_id),
                    str(chunk.document_id),
                    chunk.page_number,
                    chunk.chunk_number,
                    chunk.start_offset,
                    chunk.text,
                    chunk.sha256,
                    vector,
                    sha256(vector).hexdigest(),
                )
            )

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")

            self._check_configuration(connection)

            duplicate = connection.execute(
                """
                SELECT 1 FROM documents
                WHERE document_id = ? OR sha256 = ?
                """,
                (
                    str(document.document_id),
                    document.sha256,
                ),
            ).fetchone()

            if duplicate is not None:
                raise InvalidInputError("Document is already stored.")

            current_count = int(
                connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            )

            if current_count + len(chunks) > self._max_vectors:
                raise StorageError("Knowledge vector capacity exceeded.")

            connection.execute(
                """
                INSERT INTO documents (
                    document_id, filename, size_bytes,
                    sha256, created_at, chunk_count,
                    metadata_sha256
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(document.document_id),
                    document.filename,
                    document.size_bytes,
                    document.sha256,
                    document.created_at.isoformat(),
                    len(chunks),
                    _document_fingerprint(document, len(chunks)),
                ),
            )

            connection.executemany(
                """
                INSERT INTO chunks (
                    chunk_id, document_id, page_number,
                    chunk_number, start_offset, text,
                    text_sha256, vector, vector_sha256
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    def _lookup_document(
        self,
        statement: str,
        value: str,
    ) -> StoredDocument | None:
        """Read and verify document metadata without loading vectors."""

        with self._connection() as connection:
            connection.execute("BEGIN")
            self._check_configuration(connection)

            row = connection.execute(
                statement,
                (value,),
            ).fetchone()

            if row is None:
                return None

            try:
                document = Document(
                    document_id=UUID(row["document_id"]),
                    filename=row["filename"],
                    size_bytes=row["size_bytes"],
                    sha256=row["sha256"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )

                count = row["chunk_count"]

                if not _positive_integer(count):
                    raise ValueError("Invalid stored chunk count.")

                if _document_fingerprint(document, count) != row["metadata_sha256"]:
                    raise ValueError("Stored metadata mismatch.")

                actual_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM chunks WHERE document_id = ?",
                        (str(document.document_id),),
                    ).fetchone()[0]
                )

                if actual_count != count:
                    raise ValueError("Stored chunk count mismatch.")

            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                NexusAIError,
            ) as error:
                raise StorageError(
                    "Stored document metadata verification failed."
                ) from error

            return StoredDocument(
                document=document,
                chunk_count=count,
            )

    def find_document(
        self,
        fingerprint: str,
    ) -> StoredDocument | None:

        if (
            not isinstance(fingerprint, str)
            or fullmatch(r"[0-9a-f]{64}", fingerprint) is None
        ):
            raise InvalidInputError("Invalid document fingerprint.")

        return self._lookup_document(
            "SELECT * FROM documents WHERE sha256 = ?",
            fingerprint,
        )

    def get_document(
        self,
        document_id: UUID,
    ) -> StoredDocument:

        if not isinstance(document_id, UUID):
            raise InvalidInputError("Invalid document identifier.")

        stored = self._lookup_document(
            "SELECT * FROM documents WHERE document_id = ?",
            str(document_id),
        )

        if stored is None:
            raise DocumentNotFoundError()

        return stored

    def list_documents(self) -> tuple[StoredDocument, ...]:
        """Read verified catalogue metadata without loading vectors."""

        documents: list[StoredDocument] = []

        with self._connection() as connection:
            connection.execute("BEGIN")
            self._check_configuration(connection)

            rows = connection.execute(
                """
                SELECT d.*, COUNT(c.chunk_id) AS actual_count
                FROM documents AS d
                LEFT JOIN chunks AS c
                    ON c.document_id = d.document_id
                GROUP BY d.document_id
                ORDER BY d.created_at DESC, d.document_id
                """
            )

            try:
                for row in rows:
                    document = Document(
                        document_id=UUID(row["document_id"]),
                        filename=row["filename"],
                        size_bytes=row["size_bytes"],
                        sha256=row["sha256"],
                        created_at=datetime.fromisoformat(row["created_at"]),
                    )

                    count = row["chunk_count"]

                    if not _positive_integer(count):
                        raise ValueError("Invalid stored chunk count.")

                    if (
                        row["actual_count"] != count
                        or _document_fingerprint(document, count)
                        != row["metadata_sha256"]
                    ):
                        raise ValueError("Stored document metadata mismatch.")

                    documents.append(
                        StoredDocument(
                            document=document,
                            chunk_count=count,
                        )
                    )

            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                NexusAIError,
            ) as error:
                raise StorageError(
                    "Stored document catalogue verification failed."
                ) from error

        return tuple(documents)

    def load_snapshot(self) -> KnowledgeSnapshot:
        """Restore and verify stored document metadata and vectors."""

        with self._connection() as connection:
            connection.execute("BEGIN")

            self._check_configuration(connection)

            total = int(connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])

            if total > self._max_vectors:
                raise StorageError("Stored vector capacity exceeded.")

            documents: list[Document] = []
            expected_counts: dict[UUID, int] = {}
            actual_counts: dict[UUID, int] = {}
            chunks: list[EmbeddedChunk] = []

            try:
                for row in connection.execute(
                    "SELECT * FROM documents ORDER BY document_id"
                ):
                    document = Document(
                        document_id=UUID(row["document_id"]),
                        filename=row["filename"],
                        size_bytes=row["size_bytes"],
                        sha256=row["sha256"],
                        created_at=datetime.fromisoformat(row["created_at"]),
                    )

                    expected = row["chunk_count"]

                    if not _positive_integer(expected):
                        raise ValueError("Invalid stored chunk count.")

                    if (
                        _document_fingerprint(document, expected)
                        != row["metadata_sha256"]
                    ):
                        raise ValueError("Document metadata mismatch.")

                    documents.append(document)
                    expected_counts[document.document_id] = expected
                    actual_counts[document.document_id] = 0

                for row in connection.execute(
                    """
                    SELECT * FROM chunks
                    ORDER BY document_id, chunk_number
                    """
                ):
                    document_id = UUID(row["document_id"])

                    if document_id not in expected_counts:
                        raise ValueError("Orphaned document chunk.")

                    chunk = DocumentChunk(
                        document_id=document_id,
                        page_number=row["page_number"],
                        chunk_number=row["chunk_number"],
                        start_offset=row["start_offset"],
                        text=row["text"],
                    )

                    if (
                        str(chunk.chunk_id) != row["chunk_id"]
                        or chunk.sha256 != row["text_sha256"]
                    ):
                        raise ValueError("Stored chunk integrity mismatch.")

                    actual_counts[document_id] += 1

                    if chunk.chunk_number != actual_counts[document_id]:
                        raise ValueError("Invalid stored chunk sequence.")

                    blob = row["vector"]

                    if not isinstance(blob, bytes) or len(blob) != self._dimension * 4:
                        raise ValueError("Invalid vector binary data.")

                    if sha256(blob).hexdigest() != row["vector_sha256"]:
                        raise ValueError("Stored vector fingerprint mismatch.")

                    vector = tuple(
                        float(value)
                        for value in unpack(
                            f"<{self._dimension}f",
                            blob,
                        )
                    )

                    self._pack_vector(vector)

                    chunks.append(
                        EmbeddedChunk(
                            chunk=chunk,
                            model_key=self._model_key,
                            vector=vector,
                        )
                    )

                if expected_counts != actual_counts:
                    raise ValueError("Stored chunk counts are inconsistent.")

            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                NexusAIError,
            ) as error:
                raise StorageError(
                    "Persisted knowledge integrity verification failed."
                ) from error

            return KnowledgeSnapshot(
                documents=tuple(documents),
                chunks=tuple(chunks),
            )

    def rebuild_index(self) -> FaissVectorStore:
        """Reconstruct the FAISS index from verified stored vectors."""

        snapshot = self.load_snapshot()

        index = FaissVectorStore(
            dimension=self._dimension,
            model_key=self._model_key,
            max_vectors=self._max_vectors,
        )

        index.add(snapshot.chunks)

        return index
