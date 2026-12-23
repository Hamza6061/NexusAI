"""Persistent, private account identities and revocable sessions."""

import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Final
from uuid import uuid4

COOKIE_NAME: Final = "__Host-nexusai-account"
SESSION_SECONDS: Final = 8 * 60 * 60
MAX_ACCOUNTS: Final = 100
_TOKEN_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    email: str
    created_at: int


@dataclass(frozen=True, slots=True)
class Credential:
    account: Account
    password_hash: str = field(repr=False)


class AccountUnavailable(Exception):
    """Duplicate identifier or capacity reached."""


def session_digest(token: str | None) -> str | None:
    if token is None or not _TOKEN_PATTERN.fullmatch(token):
        return None
    return sha256(token.encode("ascii")).hexdigest()


def _account(row: sqlite3.Row) -> Account:
    return Account(str(row["id"]), str(row["email"]), int(row["created_at"]))


class SQLiteAccountStore:
    """Private identity database, separate from every workspace repository."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Create with private permissions rather than relying on the host umask.
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_sessions (
                    digest TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS account_sessions_expiry
                    ON account_sessions(expires_at);
                CREATE INDEX IF NOT EXISTS account_sessions_owner
                    ON account_sessions(account_id);
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def register(self, email: str, password_hash: str, now: int) -> Account:
        account = Account(uuid4().hex, email, now)
        try:
            with self._connect() as db:
                # Serialize the capacity check and insert, including concurrent requests.
                db.execute("BEGIN IMMEDIATE")
                count = db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
                if count >= MAX_ACCOUNTS:
                    raise AccountUnavailable()
                db.execute(
                    "INSERT INTO accounts (id,email,password_hash,created_at) VALUES (?,?,?,?)",
                    (account.id, email, password_hash, now),
                )
        except sqlite3.IntegrityError:
            raise AccountUnavailable() from None
        return account

    def credentials(self, email: str) -> Credential | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id,email,created_at,password_hash FROM accounts WHERE email=?",
                (email,),
            ).fetchone()
        return Credential(_account(row), str(row["password_hash"])) if row else None

    def start_session(self, account_id: str, previous: str | None, now: int) -> str:
        # Separate high-entropy credentials from the stored digest.
        token = token_urlsafe(32)
        digest = sha256(token.encode("ascii")).hexdigest()
        previous_digest = session_digest(previous)
        with self._connect() as db:
            # Each account has at most one current session; rotate on login.
            db.execute(
                "DELETE FROM account_sessions WHERE expires_at <= ? OR account_id = ? OR digest = ?",
                (now, account_id, previous_digest),
            )
            db.execute(
                "INSERT INTO account_sessions (digest,account_id,expires_at) VALUES (?,?,?)",
                (digest, account_id, now + SESSION_SECONDS),
            )
        return token

    def active_account(self, token: str | None, now: int) -> Account | None:
        digest = session_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            row = db.execute(
                """
                SELECT a.id,a.email,a.created_at FROM account_sessions AS s
                JOIN accounts AS a ON a.id=s.account_id
                WHERE s.digest=? AND s.expires_at>?
                """,
                (digest, now),
            ).fetchone()
        return _account(row) if row else None

    def end_session(self, token: str | None) -> None:
        digest = session_digest(token)
        if digest is not None:
            with self._connect() as db:
                db.execute("DELETE FROM account_sessions WHERE digest=?", (digest,))
