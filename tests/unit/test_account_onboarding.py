"""First-use state is additive, account scoped and session checked."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from nexusai.infrastructure.repositories.account_store import (
    SESSION_SECONDS,
    AccountUnavailable,
    SQLiteAccountStore,
)


class AccountOnboardingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "accounts.sqlite3"
        self.store = SQLiteAccountStore(self.path)
        self.alice = self.store.register("alice@example.com", "hash", 100)
        self.bob = self.store.register("bob@example.com", "hash", 100)
        self.token = self.store.start_session(self.alice.id, None, 100)
        self.other = self.store.start_session(self.bob.id, None, 100)

    def test_persistent_idempotent_completion_and_isolation(self):
        self.assertTrue(self.store.onboarding(self.alice.id, self.token, 101))
        self.assertFalse(
            self.store.onboarding(self.alice.id, self.token, 102, complete=True)
        )
        fresh = SQLiteAccountStore(self.path)
        self.assertFalse(fresh.onboarding(self.alice.id, self.token, 103))
        self.assertFalse(
            fresh.onboarding(self.alice.id, self.token, 104, complete=True)
        )
        self.assertTrue(fresh.onboarding(self.bob.id, self.other, 105))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT completed_at FROM account_onboarding WHERE account_id=?",
                    (self.alice.id,),
                ).fetchone(),
                (102,),
            )

    def test_reject_wrong_revoked_expired_and_missing_session(self):
        for token, now in [
            (self.other, 101),
            (None, 101),
            ("invalid", 101),
            (self.token, 100 + SESSION_SECONDS),
        ]:
            with self.subTest(token_present=token is not None, now=now):
                with self.assertRaises(AccountUnavailable):
                    self.store.onboarding(self.alice.id, token, now, complete=True)
        self.store.end_session(self.token)
        with self.assertRaises(AccountUnavailable):
            self.store.onboarding(self.alice.id, self.token, 105)
        replacement = self.store.start_session(self.alice.id, None, 106)
        self.assertTrue(self.store.onboarding(self.alice.id, replacement, 107))

    def test_legacy_accounts_not_enrolled_by_migration(self):
        # Simulate the database before onboarding was introduced.
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE account_onboarding")
        migrated = SQLiteAccountStore(self.path)
        self.assertFalse(migrated.onboarding(self.alice.id, self.token, 101))
        self.assertFalse(
            migrated.onboarding(self.alice.id, self.token, 102, complete=True)
        )
        account = migrated.register("new@example.com", "hash", 103)
        token = migrated.start_session(account.id, None, 104)
        self.assertTrue(migrated.onboarding(account.id, token, 105))

    def test_verified_registration_creates_marker(self):
        proof = self.store.issue_email_code("new@example.com", "register", 100)
        self.assertIsNotNone(proof)
        account = self.store.register_verified(proof, "hash", 101)
        self.assertIsNotNone(account)
        token = self.store.start_session(account.id, None, 102)
        self.assertTrue(self.store.onboarding(account.id, token, 103))

    def test_deleting_account_cascades_marker(self):
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("DELETE FROM accounts WHERE id=?", (self.alice.id,))
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM account_onboarding WHERE account_id=?",
                    (self.alice.id,),
                ).fetchone()
            )
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM account_onboarding WHERE account_id=?",
                    (self.bob.id,),
                ).fetchone()
            )
