"""Transactional local conversation memory, partitioned by owner digest."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from nexusai.core.exceptions import (
    ConversationConflictError,
    ConversationNotFoundError,
    StorageError,
)

MAX_CONVERSATIONS = 50
MAX_TURNS = 100
MAX_RECORD_CHARACTERS = 200_000


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    id: str
    title: str
    updated_at: str
    revision: int


@dataclass(frozen=True, slots=True)
class StoredTurn:
    question: str = field(repr=False)
    mode: str
    document_id: str | None
    response_json: str = field(repr=False)
    cloud_context: bool


@dataclass(frozen=True, slots=True)
class Conversation:
    summary: ConversationSummary
    turns: tuple[StoredTurn, ...]


class SQLiteConversationStore:
    """Store complete successful turns without holding a lock during inference."""

    def __init__(self, database: Path) -> None:
        self._database = database
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    owner TEXT NOT NULL,
                    id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(owner, id)
                );
                CREATE TABLE IF NOT EXISTS turns (
                    owner TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    document_id TEXT,
                    response_json TEXT NOT NULL,
                    cloud_context INTEGER NOT NULL,
                    PRIMARY KEY(owner, conversation_id, position),
                    FOREIGN KEY(owner, conversation_id)
                        REFERENCES conversations(owner, id) ON DELETE CASCADE
                );
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            self._database.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._database, timeout=5.0)) as connection:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.execute("PRAGMA secure_delete = ON")
                with connection:
                    yield connection
        except (sqlite3.Error, OSError) as error:
            raise StorageError("Conversation database operation failed.") from error

    def create(self, owner: str, title: str) -> ConversationSummary:
        identifier = str(uuid4())
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM conversations WHERE owner = ?", (owner,)
            ).fetchone()
            if count[0] >= MAX_CONVERSATIONS:
                raise ConversationConflictError("Conversation limit reached.")
            connection.execute(
                "INSERT INTO conversations VALUES (?, ?, ?, ?, 0)",
                (owner, identifier, title, now),
            )
        return ConversationSummary(identifier, title, now, 0)

    def list(self, owner: str) -> tuple[ConversationSummary, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, title, updated_at, revision
                FROM conversations WHERE owner = ?
                ORDER BY updated_at DESC, id
                """,
                (owner,),
            ).fetchall()
        return tuple(ConversationSummary(*row) for row in rows)

    def get(self, owner: str, identifier: str) -> Conversation:
        with self._connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                """
                SELECT id, title, updated_at, revision
                FROM conversations WHERE owner = ? AND id = ?
                """,
                (owner, identifier),
            ).fetchone()
            if row is None:
                raise ConversationNotFoundError()
            turns = connection.execute(
                """
                SELECT question, mode, document_id, response_json, cloud_context
                FROM turns WHERE owner = ? AND conversation_id = ?
                ORDER BY position
                """,
                (owner, identifier),
            ).fetchall()
        return Conversation(
            ConversationSummary(*row),
            tuple(
                StoredTurn(question, mode, doc, response, bool(eligible))
                for question, mode, doc, response, eligible in turns
            ),
        )

    def append(
        self,
        owner: str,
        identifier: str,
        expected_revision: int,
        turn: StoredTurn,
    ) -> None:
        if len(turn.response_json) > MAX_RECORD_CHARACTERS:
            raise ConversationConflictError("Conversation response too large.")
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE conversations
                SET revision = revision + 1, updated_at = ?
                WHERE owner = ? AND id = ? AND revision = ? AND revision < ?
                """,
                (
                    datetime.now(UTC).isoformat(),
                    owner,
                    identifier,
                    expected_revision,
                    MAX_TURNS,
                ),
            )
            if cursor.rowcount != 1:
                raise ConversationConflictError()
            connection.execute(
                "INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    owner,
                    identifier,
                    expected_revision + 1,
                    turn.question,
                    turn.mode,
                    turn.document_id,
                    turn.response_json,
                    int(turn.cloud_context),
                ),
            )

    def rename(self, owner: str, identifier: str, title: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE conversations SET title = ? WHERE owner = ? AND id = ?",
                (title, owner, identifier),
            )
            if cursor.rowcount != 1:
                raise ConversationNotFoundError()

    def delete(self, owner: str, identifier: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE owner = ? AND id = ?",
                (owner, identifier),
            )
            if cursor.rowcount != 1:
                raise ConversationNotFoundError()

    def clear(self, owner: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM conversations WHERE owner = ?", (owner,))
