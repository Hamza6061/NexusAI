"""Persistent, private account identities and revocable sessions."""

import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Final, Literal
from uuid import uuid4

from nexusai.core.account_policy import AccountQuotas
from nexusai.domain.interfaces.account_email import EmailPurpose

COOKIE_NAME: Final = "__Host-nexusai-account"
SESSION_SECONDS: Final = 8 * 60 * 60
MAX_ACCOUNTS: Final = 100
EMAIL_CODE_SECONDS: Final = 15 * 60
EMAIL_RESEND_SECONDS: Final = 90
MAX_EMAIL_CHALLENGES: Final = 500
INVITATION_SECONDS: Final = 7 * 24 * 60 * 60
MAX_INVITATIONS: Final = 100
_TOKEN_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    email: str
    created_at: int
    role: Literal["user", "admin"] = "user"
    status: Literal["active", "suspended", "deleting"] = "active"
    quotas: AccountQuotas = field(default_factory=AccountQuotas)


@dataclass(frozen=True, slots=True)
class Invitation:
    id: str
    email: str
    created_at: int
    expires_at: int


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


class AdministrationConflict(Exception):
    """The requested account change is not permitted."""


class AccountMissing(Exception):
    """The target account does not exist."""


ACCOUNT_FIELDS = (
    "a.id,a.email,a.created_at,"
    "COALESCE(c.role,'user') AS role, COALESCE(c.status,'active') AS status,"
    "COALESCE(c.quotas,'{}') AS quotas"
)
ACCOUNT_FROM = " FROM accounts a LEFT JOIN account_controls c ON c.account_id=a.id "
ACCOUNT_SELECT = "SELECT " + ACCOUNT_FIELDS + ACCOUNT_FROM


def _account(row: sqlite3.Row) -> Account:
    role = row["role"]
    status = row["status"]
    if role not in ("user", "admin") or status not in (
        "active",
        "suspended",
        "deleting",
    ):
        raise AdministrationConflict("Invalid stored account policy.")
    return Account(
        str(row["id"]),
        str(row["email"]),
        int(row["created_at"]),
        role,
        status,
        AccountQuotas.model_validate_json(row["quotas"]),
    )


def _find(db: sqlite3.Connection, identifier: str) -> Account:
    row = db.execute(ACCOUNT_SELECT + "WHERE a.id=?", (identifier,)).fetchone()
    if row is None:
        raise AccountMissing()
    return _account(row)


def _record(
    db: sqlite3.Connection,
    actor: str,
    target: str,
    action: str,
    now: int,
    detail: dict[str, object] | None = None,
) -> None:
    db.execute(
        "INSERT INTO administration_audit(actor_id,target_id,action,created_at,detail) "
        "VALUES(?,?,?,?,?)",
        (actor, target, action, now, json.dumps(detail or {}, separators=(",", ":"))),
    )


def _write_policy(db: sqlite3.Connection, account: Account) -> None:
    db.execute(
        """
        INSERT INTO account_controls(account_id,role,status,quotas)
        VALUES(?,?,?,?)
        ON CONFLICT(account_id) DO UPDATE SET
            role=excluded.role,status=excluded.status,quotas=excluded.quotas
        """,
        (account.id, account.role, account.status, account.quotas.model_dump_json()),
    )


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
                CREATE TABLE IF NOT EXISTS account_controls (
                    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user','admin')),
                    status TEXT NOT NULL CHECK(status IN ('active','suspended','deleting')),
                    quotas TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_onboarding (
                    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                    completed_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS verified_account_emails (
                    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                    verified_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_email_challenges (
                    digest TEXT PRIMARY KEY,
                    email TEXT NOT NULL,
                    purpose TEXT NOT NULL CHECK(purpose IN ('register','reset')),
                    account_id TEXT REFERENCES accounts(id) ON DELETE CASCADE,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    UNIQUE(email,purpose),
                    CHECK((purpose='register' AND account_id IS NULL)
                        OR (purpose='reset' AND account_id IS NOT NULL))
                );
                CREATE INDEX IF NOT EXISTS account_email_challenges_owner
                    ON account_email_challenges(account_id);
                CREATE TABLE IF NOT EXISTS account_invitations (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    digest TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_invitation_proofs (
                    challenge_digest TEXT PRIMARY KEY REFERENCES
                        account_email_challenges(digest) ON DELETE CASCADE,
                    invitation_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS administration_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    detail TEXT NOT NULL
                );
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    @staticmethod
    def _insert_account(
        db: sqlite3.Connection, email: str, password_hash: str, now: int
    ) -> Account:
        account = Account(uuid4().hex, email, now)
        count = db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if count >= MAX_ACCOUNTS:
            raise AccountUnavailable()
        db.execute(
            "INSERT INTO accounts (id,email,password_hash,created_at) VALUES (?,?,?,?)",
            (account.id, email, password_hash, now),
        )
        db.execute(
            "INSERT INTO account_onboarding(account_id) VALUES (?)", (account.id,)
        )
        return account

    def register(self, email: str, password_hash: str, now: int) -> Account:
        try:
            with self._connect() as db:
                # Serialize the capacity check and insert, including concurrent requests.
                db.execute("BEGIN IMMEDIATE")
                return self._insert_account(db, email, password_hash, now)
        except sqlite3.IntegrityError:
            raise AccountUnavailable() from None

    @staticmethod
    def _require_invitation_admin(db: sqlite3.Connection, actor: str) -> None:
        operator = _find(db, actor)
        if operator.role != "admin" or operator.status != "active":
            raise AdministrationConflict()

    def issue_invitation(
        self, actor: str, email: str, now: int
    ) -> tuple[Invitation, str]:
        """Return a single-use secret once, to an active administrator."""
        token = token_urlsafe(32)
        invitation = Invitation(uuid4().hex, email, now, now + INVITATION_SECONDS)
        digest = sha256(token.encode("ascii")).hexdigest()
        try:
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self._require_invitation_admin(db, actor)
                db.execute(
                    "DELETE FROM account_invitations WHERE expires_at<=?", (now,)
                )
                if db.execute(
                    "SELECT 1 FROM accounts WHERE email=?", (email,)
                ).fetchone():
                    raise AdministrationConflict()
                count = db.execute(
                    "SELECT COUNT(*) FROM account_invitations"
                ).fetchone()[0]
                if count >= MAX_INVITATIONS:
                    raise AdministrationConflict()
                db.execute(
                    "INSERT INTO account_invitations(id,email,digest,created_at,expires_at) "
                    "VALUES(?,?,?,?,?)",
                    (invitation.id, email, digest, now, invitation.expires_at),
                )
                _record(db, actor, invitation.id, "issue_invitation", now)
        except sqlite3.IntegrityError:
            raise AdministrationConflict() from None
        return invitation, token

    def list_invitations(self, actor: str, now: int) -> list[Invitation]:
        with self._connect() as db:
            db.execute("BEGIN")
            self._require_invitation_admin(db, actor)
            rows = db.execute(
                "SELECT id,email,created_at,expires_at FROM account_invitations "
                "WHERE expires_at>? ORDER BY created_at,id",
                (now,),
            ).fetchall()
            return [
                Invitation(
                    str(row["id"]),
                    str(row["email"]),
                    int(row["created_at"]),
                    int(row["expires_at"]),
                )
                for row in rows
            ]

    def revoke_invitation(self, actor: str, identifier: str, now: int) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_invitation_admin(db, actor)
            deleted = db.execute(
                "DELETE FROM account_invitations WHERE id=?", (identifier,)
            )
            if deleted.rowcount != 1:
                raise AccountMissing()
            # Retain the proof binding until its challenge expires. A missing
            # invitation makes that proof unusable, even after a mode change.
            _record(db, actor, identifier, "revoke_invitation", now)

    def issue_email_code(
        self,
        email: str,
        purpose: EmailPurpose,
        now: int,
        *,
        invitation: str | None = None,
        invite_required: bool = False,
    ) -> str | None:
        """Issue a bounded, expiring challenge only for an eligible mailbox.

        The returned secret is for the injected sender only. Store only its digest.
        Never create an account or change credentials when a code is requested.
        """
        token = token_urlsafe(32)
        digest = sha256(token.encode("ascii")).hexdigest()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM account_email_challenges WHERE expires_at<=?", (now,)
            )
            row = db.execute(ACCOUNT_SELECT + "WHERE a.email=?", (email,)).fetchone()
            account_id: str | None = None
            invitation_id: str | None = None
            if purpose == "register":
                if invite_required or invitation is not None:
                    proof = db.execute(
                        "SELECT id FROM account_invitations "
                        "WHERE digest=? AND email=? AND expires_at>?",
                        (session_digest(invitation), email, now),
                    ).fetchone()
                    if proof is None:
                        return None
                    invitation_id = str(proof["id"])
                if row is not None:
                    return None
                count = db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
                if count >= MAX_ACCOUNTS:
                    return None
            elif purpose == "reset":
                if row is None:
                    return None
                account = _account(row)
                verified = db.execute(
                    "SELECT 1 FROM verified_account_emails WHERE account_id=?",
                    (account.id,),
                ).fetchone()
                # Privileged and legacy unverified accounts require operator recovery.
                if not verified or account.status != "active" or account.role != "user":
                    return None
                account_id = account.id
            else:
                raise ValueError("Unknown email challenge purpose.")
            existing = db.execute(
                "SELECT issued_at FROM account_email_challenges WHERE email=? AND purpose=?",
                (email, purpose),
            ).fetchone()
            if existing and int(existing["issued_at"]) + EMAIL_RESEND_SECONDS > now:
                return None
            count = db.execute(
                "SELECT COUNT(*) FROM account_email_challenges"
            ).fetchone()[0]
            if existing is None and count >= MAX_EMAIL_CHALLENGES:
                return None
            # Rotation removes the old proof binding through its foreign key.
            db.execute(
                "DELETE FROM account_email_challenges WHERE email=? AND purpose=?",
                (email, purpose),
            )
            db.execute(
                """
                INSERT INTO account_email_challenges
                    (digest,email,purpose,account_id,issued_at,expires_at)
                VALUES(?,?,?,?,?,?)
                """,
                (digest, email, purpose, account_id, now, now + EMAIL_CODE_SECONDS),
            )
            if invitation_id is not None:
                db.execute(
                    "INSERT INTO account_invitation_proofs(challenge_digest,invitation_id) "
                    "VALUES(?,?)",
                    (digest, invitation_id),
                )
        return token

    def register_verified(
        self, code: str, password_hash: str, now: int, *, invite_required: bool = False
    ) -> Account | None:
        """Atomically create the first account only after mailbox proof."""
        digest = session_digest(code)
        if digest is None:
            return None
        try:
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT c.email,p.invitation_id,i.id AS valid_invitation "
                    "FROM account_email_challenges c "
                    "LEFT JOIN account_invitation_proofs p ON p.challenge_digest=c.digest "
                    "LEFT JOIN account_invitations i ON i.id=p.invitation_id "
                    "AND i.email=c.email AND i.expires_at>? "
                    "WHERE c.digest=? AND c.purpose='register' AND c.expires_at>?",
                    (now, digest, now),
                ).fetchone()
                if row is None:
                    return None
                if (invite_required or row["invitation_id"] is not None) and (
                    row["valid_invitation"] is None
                ):
                    return None
                account = self._insert_account(
                    db, str(row["email"]), password_hash, now
                )
                if row["valid_invitation"] is not None:
                    db.execute(
                        "DELETE FROM account_invitations WHERE id=?",
                        (row["valid_invitation"],),
                    )
                    _record(
                        db,
                        "invited-registration",
                        account.id,
                        "consume_invitation",
                        now,
                        {"invitation_id": str(row["valid_invitation"])},
                    )
                db.execute(
                    "INSERT INTO verified_account_emails(account_id,verified_at) VALUES(?,?)",
                    (account.id, now),
                )
                db.execute(
                    "DELETE FROM account_email_challenges WHERE digest=?", (digest,)
                )
                return account
        except (AccountUnavailable, sqlite3.IntegrityError):
            return None

    def reset_verified_password(
        self, code: str, password_hash: str, now: int
    ) -> str | None:
        """Atomically consume the proof, change the hash and revoke sessions."""
        digest = session_digest(code)
        if digest is None:
            return None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT account_id,email FROM account_email_challenges "
                "WHERE digest=? AND purpose='reset' AND expires_at>?",
                (digest, now),
            ).fetchone()
            if row is None:
                return None
            try:
                account = _find(db, str(row["account_id"]))
            except AccountMissing:
                return None
            verified = db.execute(
                "SELECT 1 FROM verified_account_emails WHERE account_id=?",
                (account.id,),
            ).fetchone()
            if (
                not verified
                or account.status != "active"
                or account.role != "user"
                or account.email != str(row["email"])
            ):
                return None
            db.execute(
                "UPDATE accounts SET password_hash=? WHERE id=?",
                (password_hash, account.id),
            )
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (account.id,))
            db.execute(
                "DELETE FROM account_email_challenges WHERE account_id=?", (account.id,)
            )
            return account.email

    def credentials(self, email: str) -> Credential | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT "
                + ACCOUNT_FIELDS
                + ",a.password_hash"
                + ACCOUNT_FROM
                + "WHERE a.email=?",
                (email,),
            ).fetchone()
        return Credential(_account(row), str(row["password_hash"])) if row else None

    def start_session(
        self,
        account_id: str,
        previous: str | None,
        now: int,
        *,
        expected_password_hash: str | None = None,
    ) -> str:
        # Separate high-entropy credentials from the stored digest.
        token = token_urlsafe(32)
        digest = sha256(token.encode("ascii")).hexdigest()
        previous_digest = session_digest(previous)
        with self._connect() as db:
            # Serialize with administrative suspension and revocation.
            db.execute("BEGIN IMMEDIATE")
            try:
                account = _find(db, account_id)
            except AccountMissing:
                raise AccountUnavailable() from None
            if account.status != "active":
                raise AccountUnavailable()
            if expected_password_hash is not None:
                # A reset can race with scrypt verification outside this transaction.
                # Never start a new session using an already replaced credential.
                row = db.execute(
                    "SELECT password_hash FROM accounts WHERE id=?", (account_id,)
                ).fetchone()
                if row is None or row["password_hash"] != expected_password_hash:
                    raise AccountUnavailable()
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
                ACCOUNT_SELECT + "JOIN account_sessions s ON s.account_id=a.id "
                "WHERE s.digest=? AND s.expires_at>? "
                "AND COALESCE(c.status,'active')='active'",
                (digest, now),
            ).fetchone()
        return _account(row) if row else None

    def onboarding(
        self,
        account_id: str,
        token: str | None,
        now: int,
        *,
        complete: bool = False,
    ) -> bool:
        """Read or dismiss first-use guidance for the current active session.

        Missing rows represent accounts created before this feature.
        """
        digest = session_digest(token)
        if digest is None:
            raise AccountUnavailable()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE" if complete else "BEGIN")
            session = db.execute(
                ACCOUNT_SELECT + "JOIN account_sessions s ON s.account_id=a.id "
                "WHERE s.digest=? AND s.expires_at>? AND a.id=? "
                "AND COALESCE(c.status,'active')='active'",
                (digest, now, account_id),
            ).fetchone()
            if session is None:
                raise AccountUnavailable()
            if complete:
                db.execute(
                    "UPDATE account_onboarding SET completed_at=? "
                    "WHERE account_id=? AND completed_at IS NULL",
                    (now, account_id),
                )
                return False
            row = db.execute(
                "SELECT completed_at FROM account_onboarding WHERE account_id=?",
                (account_id,),
            ).fetchone()
            return row is not None and row["completed_at"] is None

    def end_session(self, token: str | None) -> None:
        digest = session_digest(token)
        if digest is not None:
            with self._connect() as db:
                db.execute("DELETE FROM account_sessions WHERE digest=?", (digest,))

    def list_accounts(self) -> list[Account]:
        with self._connect() as db:
            rows = db.execute(ACCOUNT_SELECT + "ORDER BY a.created_at,a.id").fetchall()
        return [_account(row) for row in rows]

    def get_account(self, identifier: str) -> Account:
        with self._connect() as db:
            return _find(db, identifier)

    def manage_account(
        self,
        actor: str,
        target: str,
        action: Literal["suspend", "activate", "revoke_sessions", "set_quotas"],
        now: int,
        quotas: AccountQuotas | None = None,
    ) -> Account:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            operator = _find(db, actor)
            account = _find(db, target)
            if (
                operator.role != "admin"
                or operator.status != "active"
                or account.role != "user"
                or account.status == "deleting"
            ):
                raise AdministrationConflict()
            details: dict[str, object] = {}
            if action == "suspend":
                account = replace(account, status="suspended")
            elif action == "activate":
                account = replace(account, status="active")
            elif action == "set_quotas" and quotas is not None:
                account = replace(account, quotas=quotas)
                details = {"quotas": quotas.overrides()}
            elif action != "revoke_sessions":
                raise AdministrationConflict()
            _write_policy(db, account)
            if action in ("suspend", "revoke_sessions"):
                db.execute("DELETE FROM account_sessions WHERE account_id=?", (target,))
                db.execute(
                    "DELETE FROM account_email_challenges WHERE account_id=?", (target,)
                )
            _record(db, actor, target, action, now, details)
            return account

    def audit(self, *, before: int | None = None) -> list[dict[str, object]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,actor_id,target_id,action,created_at,detail "
                "FROM administration_audit WHERE (? IS NULL OR id<?) "
                "ORDER BY id DESC LIMIT 100",
                (before, before),
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "actor_id": str(row["actor_id"]),
                "target_id": str(row["target_id"]),
                "action": str(row["action"]),
                "created_at": int(row["created_at"]),
                "detail": json.loads(row["detail"]),
            }
            for row in rows
        ]

    def operator_role(
        self, target: str, role: Literal["user", "admin"], now: int
    ) -> Account:
        """Offline only; caller must hold the maintenance lock."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            account = _find(db, target)
            if account.status != "active":
                raise AdministrationConflict()
            account = replace(account, role=role)
            _write_policy(db, account)
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (target,))
            db.execute(
                "DELETE FROM account_email_challenges WHERE account_id=?", (target,)
            )
            _record(db, "local-operator", target, "set_role", now, {"role": role})
            return account

    def begin_deletion(self, target: str, now: int) -> None:
        """Persist the irreversible deleting state before removing the files."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            account = _find(db, target)
            if account.role != "user" or account.status not in (
                "suspended",
                "deleting",
            ):
                raise AdministrationConflict()
            if account.status != "deleting":
                _write_policy(db, replace(account, status="deleting"))
                db.execute("DELETE FROM account_sessions WHERE account_id=?", (target,))
                db.execute(
                    "DELETE FROM account_email_challenges WHERE account_id=?", (target,)
                )
                _record(db, "local-operator", target, "delete_started", now)

    def finish_deletion(self, target: str, now: int) -> None:
        """Remove user identity and credentials after the tenant files are gone."""
        with self._connect() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            account = _find(db, target)
            if account.status != "deleting" or account.role != "user":
                raise AdministrationConflict()
            db.execute("DELETE FROM accounts WHERE id=?", (target,))
            _record(db, "local-operator", target, "delete_completed", now)
