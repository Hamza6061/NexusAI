"""Exercise the email proof store with SQLite and deterministic timestamps."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from nexusai.infrastructure.repositories import account_store
from nexusai.infrastructure.repositories.account_store import (
    EMAIL_CODE_SECONDS,
    EMAIL_RESEND_SECONDS,
    AccountUnavailable,
    SQLiteAccountStore,
    session_digest,
)


class AccountEmailStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "accounts.sqlite3"
        self.store = SQLiteAccountStore(self.path)
        self.email = "fixture@example.com"

    def verified_account(self):
        code = self.store.issue_email_code(self.email, "register", 100)
        self.assertIsNotNone(code)
        account = self.store.register_verified(code, "first-hash", 101)
        self.assertIsNotNone(account)
        return account

    def test_registration_requires_mailbox_code_and_does_not_store_plaintext(self):
        code = self.store.issue_email_code(self.email, "register", 100)
        self.assertIsNotNone(code)
        self.assertEqual(len(code), 43)
        self.assertIsNone(self.store.credentials(self.email))
        self.assertIsNone(
            self.store.reset_verified_password(code, "wrong-purpose", 101)
        )
        self.assertIsNone(self.store.register_verified("a" * 43, "wrong", 101))
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT digest,expires_at FROM account_email_challenges"
            ).fetchone()
            self.assertEqual(row, (session_digest(code), 100 + EMAIL_CODE_SECONDS))
            self.assertNotIn(code.encode(), self.path.read_bytes())
        reopened = SQLiteAccountStore(self.path)
        account = reopened.register_verified(code, "first-hash", 101)
        self.assertEqual(account.email, self.email)
        self.assertIsNone(reopened.register_verified(code, "replay", 102))
        self.assertEqual(reopened.credentials(self.email).password_hash, "first-hash")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute(
                    "SELECT verified_at FROM verified_account_emails"
                ).fetchone(),
                (101,),
            )

    def test_cooldown_rotation_and_expiration(self):
        original = self.store.issue_email_code(self.email, "register", 100)
        self.assertIsNone(
            self.store.issue_email_code(
                self.email, "register", 100 + EMAIL_RESEND_SECONDS - 1
            )
        )
        now = 100 + EMAIL_RESEND_SECONDS
        replacement = self.store.issue_email_code(self.email, "register", now)
        self.assertNotEqual(original, replacement)
        self.assertIsNone(self.store.register_verified(original, "first", now))
        self.assertIsNone(
            self.store.register_verified(replacement, "late", now + EMAIL_CODE_SECONDS)
        )
        self.assertIsNone(self.store.credentials(self.email))
        new = self.store.issue_email_code(
            self.email, "register", now + EMAIL_CODE_SECONDS
        )
        self.assertIsNotNone(new)
        self.assertIsNotNone(
            self.store.register_verified(new, "valid", now + EMAIL_CODE_SECONDS + 1)
        )

    def test_only_verified_unprivileged_active_accounts_can_reset(self):
        self.assertIsNone(self.store.issue_email_code(self.email, "reset", 100))
        legacy = self.store.register("legacy@example.com", "legacy", 100)
        self.assertIsNone(self.store.issue_email_code(legacy.email, "reset", 101))
        self.assertIsNone(self.store.issue_email_code(legacy.email, "register", 101))
        user = self.verified_account()
        code = self.store.issue_email_code(user.email, "reset", 102)
        self.assertIsNotNone(code)
        self.store.operator_role(user.id, "admin", 103)
        self.assertIsNone(self.store.reset_verified_password(code, "new", 104))
        self.assertIsNone(self.store.issue_email_code(user.email, "reset", 104))
        self.store.operator_role(user.id, "user", 105)
        operator = self.store.operator_role(legacy.id, "admin", 105)
        code = self.store.issue_email_code(user.email, "reset", 106)
        self.assertIsNotNone(code)
        self.store.manage_account(operator.id, user.id, "suspend", 107)
        self.assertIsNone(self.store.issue_email_code(user.email, "reset", 108))
        self.store.manage_account(operator.id, user.id, "activate", 109)
        self.assertIsNone(self.store.reset_verified_password(code, "new", 110))

    def test_reset_revokes_sessions_rejects_replay_and_stale_login(self):
        user = self.verified_account()
        other = self.store.register("other@example.com", "other-hash", 101)
        active = self.store.start_session(user.id, None, 102)
        unrelated = self.store.start_session(other.id, None, 103)
        code = self.store.issue_email_code(user.email, "reset", 104)
        self.assertIsNone(self.store.register_verified(code, "misuse", 105))
        self.assertEqual(
            self.store.reset_verified_password(code, "new-hash", 106), user.email
        )
        self.assertIsNone(self.store.active_account(active, 107))
        self.assertEqual(self.store.active_account(unrelated, 107), other)
        self.assertIsNone(self.store.reset_verified_password(code, "replay", 107))
        self.assertEqual(self.store.credentials(user.email).password_hash, "new-hash")
        with self.assertRaises(AccountUnavailable):
            self.store.start_session(
                user.id, None, 107, expected_password_hash="first-hash"
            )
        token = self.store.start_session(
            user.id, None, 108, expected_password_hash="new-hash"
        )
        self.assertEqual(self.store.active_account(token, 108), user)

    def test_concurrent_registration_and_reset_have_one_winner(self):
        code = self.store.issue_email_code(self.email, "register", 100)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda h: self.store.register_verified(code, h, 101),
                    ["hash-a", "hash-b"],
                )
            )
        self.assertEqual(sum(result is not None for result in results), 1)
        code = self.store.issue_email_code(self.email, "reset", 102)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda h: self.store.reset_verified_password(code, h, 103),
                    ["reset-a", "reset-b"],
                )
            )
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_capacity_and_existing_account_cannot_be_replaced(self):
        with patch.object(account_store, "MAX_EMAIL_CHALLENGES", 1):
            code = self.store.issue_email_code(self.email, "register", 100)
            self.assertIsNone(
                self.store.issue_email_code("other@example.com", "register", 101)
            )
        account = self.store.register(self.email, "legacy-hash", 101)
        self.assertIsNone(self.store.register_verified(code, "replacement", 102))
        self.assertEqual(self.store.credentials(self.email).account, account)
        self.assertEqual(
            self.store.credentials(self.email).password_hash, "legacy-hash"
        )
        with patch.object(account_store, "MAX_ACCOUNTS", 1):
            self.assertIsNone(
                self.store.issue_email_code("third@example.com", "register", 103)
            )

    def test_legacy_database_migrates_without_changing_credentials_or_session(self):
        legacy_path = Path(self.directory.name) / "legacy.sqlite3"
        token = "q" * 43
        with closing(sqlite3.connect(legacy_path)) as db, db:
            db.executescript(
                """
                CREATE TABLE accounts (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, created_at INTEGER NOT NULL
                );
                CREATE TABLE account_sessions (
                    digest TEXT PRIMARY KEY, account_id TEXT NOT NULL
                    REFERENCES accounts(id) ON DELETE CASCADE, expires_at INTEGER NOT NULL
                );
                """
            )
            db.execute(
                "INSERT INTO accounts VALUES(?,?,?,?)",
                ("a" * 32, self.email, "legacy-hash", 100),
            )
            db.execute(
                "INSERT INTO account_sessions VALUES(?,?,?)",
                (session_digest(token), "a" * 32, 200),
            )
        migrated = SQLiteAccountStore(legacy_path)
        self.assertEqual(migrated.credentials(self.email).password_hash, "legacy-hash")
        self.assertEqual(migrated.active_account(token, 150).email, self.email)
        self.assertIsNone(migrated.issue_email_code(self.email, "reset", 150))

    def test_expired_reset_does_not_revoke_existing_session(self):
        user = self.verified_account()
        token = self.store.start_session(user.id, None, 102)
        code = self.store.issue_email_code(user.email, "reset", 103)
        expired = 103 + EMAIL_CODE_SECONDS
        self.assertIsNone(
            self.store.reset_verified_password(code, "late-hash", expired)
        )
        self.assertEqual(self.store.active_account(token, expired), user)
        self.assertEqual(self.store.credentials(user.email).password_hash, "first-hash")

    def test_deletion_cascades_verified_email_and_reset_proof(self):
        user = self.verified_account()
        admin = self.store.register("admin@example.com", "admin-hash", 100)
        self.store.operator_role(admin.id, "admin", 101)
        code = self.store.issue_email_code(user.email, "reset", 102)
        self.assertIsNotNone(code)
        self.store.manage_account(admin.id, user.id, "suspend", 103)
        self.store.begin_deletion(user.id, 104)
        self.store.finish_deletion(user.id, 105)
        self.assertIsNone(self.store.reset_verified_password(code, "deleted", 106))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM verified_account_emails").fetchone(),
                (0,),
            )


if __name__ == "__main__":
    unittest.main()
