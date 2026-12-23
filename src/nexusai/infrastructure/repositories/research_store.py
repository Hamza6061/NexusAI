"""Bounded, owner-partitioned storage of dated model-generated research reports."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from math import fsum, hypot, isclose, isfinite
from pathlib import Path
from uuid import uuid4

from nexusai.core.exceptions import ResearchLimitError, StorageError
from nexusai.domain.interfaces.embedding_model import EmbeddingVector

MAX_REPORTS = 100
MAX_REPORT_CHARACTERS = 100_000
FRESHNESS_DAYS = 30


@dataclass(frozen=True, slots=True)
class SavedResearch:
    id: str
    question: str = field(repr=False)
    created_at: str
    response_json: str = field(repr=False)
    score: float = 0.0


def _checked_vector(values: object, dimension: int) -> EmbeddingVector:
    if not isinstance(values, (tuple, list)) or len(values) != dimension:
        raise StorageError("Invalid research embedding dimensions.")
    if any(type(value) not in (float, int) for value in values):
        raise StorageError("Invalid research embedding values.")
    vector = tuple(float(value) for value in values)
    if not all(isfinite(value) for value in vector) or not isclose(
        hypot(*vector), 1.0, rel_tol=0.0, abs_tol=1e-4
    ):
        raise StorageError("Invalid research embedding norm.")
    return vector


class SQLiteResearchStore:
    """Store summaries as summaries, with citations and embedding identity."""

    def __init__(self, database: Path, owner: str) -> None:
        self._database = database
        self._owner = owner
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS research_reports (
                    owner TEXT NOT NULL,
                    id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    model_key TEXT NOT NULL,
                    vector_json TEXT NOT NULL,
                    PRIMARY KEY (owner, id)
                )
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            self._database.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._database, timeout=5.0)) as connection:
                connection.execute("PRAGMA secure_delete = ON")
                with connection:
                    yield connection
        except (sqlite3.Error, OSError) as error:
            raise StorageError("Research storage operation failed.") from error

    def ensure_capacity(self) -> None:
        with self._connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM research_reports WHERE owner = ?",
                (self._owner,),
            ).fetchone()[0]
            if count >= MAX_REPORTS:
                raise ResearchLimitError()

    def save(
        self,
        question: str,
        response_json: str,
        model_key: str,
        vector: EmbeddingVector,
    ) -> str:
        if not question or len(question) > 1000:
            raise StorageError("Invalid saved question.")
        if not response_json or len(response_json) > MAX_REPORT_CHARACTERS:
            raise StorageError("Research report exceeds storage budget.")
        if not vector or not model_key:
            raise StorageError("Missing research embedding identity.")
        vector = _checked_vector(vector, len(vector))
        identifier = str(uuid4())
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM research_reports WHERE owner = ?",
                (self._owner,),
            ).fetchone()[0]
            if count >= MAX_REPORTS:
                raise ResearchLimitError()
            connection.execute(
                "INSERT INTO research_reports VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    self._owner,
                    identifier,
                    question,
                    datetime.now(UTC).isoformat(),
                    response_json,
                    model_key,
                    json.dumps(vector, allow_nan=False),
                ),
            )
        return identifier

    def search(
        self, model_key: str, vector: EmbeddingVector, *, limit: int = 3
    ) -> tuple[SavedResearch, ...]:
        query_vector = _checked_vector(vector, len(vector))
        if not 1 <= limit <= 5:
            raise StorageError("Invalid research retrieval limit.")
        cutoff = (datetime.now(UTC) - timedelta(days=FRESHNESS_DAYS)).isoformat()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, question, created_at, response_json, vector_json
                FROM research_reports
                WHERE owner = ? AND model_key = ? AND created_at >= ?
                ORDER BY created_at DESC, id
                LIMIT ?
                """,
                (self._owner, model_key, cutoff, MAX_REPORTS),
            ).fetchall()
        reports: list[SavedResearch] = []
        for identifier, question, created_at, response_json, vector_json in rows:
            try:
                stored_vector = _checked_vector(json.loads(vector_json), len(vector))
            except (ValueError, TypeError) as error:
                raise StorageError("Invalid saved research vector.") from error
            score = fsum(
                a * b for a, b in zip(query_vector, stored_vector, strict=True)
            )
            if score >= 0.35:
                reports.append(
                    SavedResearch(
                        id=str(identifier),
                        question=str(question),
                        created_at=str(created_at),
                        response_json=str(response_json),
                        score=min(1.0, score),
                    )
                )
        reports.sort(key=lambda item: item.score, reverse=True)
        return tuple(reports[:limit])

    def clear(self) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM research_reports WHERE owner = ?", (self._owner,)
            )
