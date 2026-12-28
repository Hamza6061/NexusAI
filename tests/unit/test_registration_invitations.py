"""Invitation proof binding, expiry and atomic consumption."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from nexusai.infrastructure.repositories import account_store
from nexusai.infrastructure.repositories.account_store import (
    EMAIL_RESEND_SECONDS,
    INVITATION_SECONDS,
    AdministrationConflict,
    SQLiteAccountStore,
)


class RegistrationInvitationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = SQLiteAccountStore(Path(directory.name) / "accounts.sqlite3")
        self.admin = self.store.register("admin@example.com", "hash", 1)
        self.store.operator_role(self.admin.id, "admin", 1)
        self.email = "pilot@example.com"
        self.now = 1000

    def invite(self):
        return self.store.issue_invitation(self.admin.id, self.email, self.now)

    def proof(self, token, now):
        result = self.store.issue_email_code(
            self.email, "register", now, invitation=token, invite_required=True
        )
        self.assertIsNotNone(result)
        return result

    def test_invitation_must_be_valid_at_completion_even_before_proof_expires(self):
        _, token = self.invite()
        expiry = self.now + INVITATION_SECONDS
        proof = self.proof(token, expiry - 1)
        self.assertIsNone(
            self.store.register_verified(proof, "hash", expiry, invite_required=True)
        )
        self.assertIsNone(
            self.store.issue_email_code(
                self.email, "register", expiry, invitation=token, invite_required=True
            )
        )
        self.assertIsNone(self.store.credentials(self.email))

    def test_unbound_proof_cannot_bypass_invitation_mode(self):
        proof = self.store.issue_email_code(self.email, "register", self.now)
        self.assertIsNone(
            self.store.register_verified(proof, "hash", self.now, invite_required=True)
        )
        _, token = self.invite()
        self.assertIsNone(
            self.store.issue_email_code(
                self.email, "register", self.now, invitation=token, invite_required=True
            )
        )
        later = self.now + EMAIL_RESEND_SECONDS
        bound = self.proof(token, later)
        self.assertIsNone(
            self.store.register_verified(proof, "hash", later, invite_required=True)
        )
        self.assertIsNotNone(
            self.store.register_verified(bound, "hash", later, invite_required=True)
        )

    def test_rotation_and_concurrent_completion(self):
        _, token = self.invite()
        old = self.proof(token, self.now)
        later = self.now + EMAIL_RESEND_SECONDS
        proof = self.proof(token, later)
        self.assertIsNone(
            self.store.register_verified(old, "hash", later, invite_required=True)
        )

        def complete(_):
            return self.store.register_verified(
                proof, "hash", later, invite_required=True
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(complete, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self.store.list_invitations(self.admin.id, later), [])

    def test_capacity_duplicate_and_non_admin_denied(self):
        user = self.store.register("ordinary@example.com", "hash", 1)
        with self.assertRaises(AdministrationConflict):
            self.store.issue_invitation(user.id, self.email, self.now)
        invitation, _ = self.invite()
        with self.assertRaises(AdministrationConflict):
            self.invite()
        with self.assertRaises(AdministrationConflict):
            self.store.revoke_invitation(user.id, invitation.id, self.now)
        with self.assertRaises(AdministrationConflict):
            self.store.list_invitations(user.id, self.now)
        with patch.object(account_store, "MAX_INVITATIONS", 1):
            with self.assertRaises(AdministrationConflict):
                self.store.issue_invitation(
                    self.admin.id, "other@example.com", self.now
                )
        self.assertEqual(
            self.store.list_invitations(self.admin.id, self.now), [invitation]
        )

    def test_invitation_reissue_never_revives_old_proof(self):
        invitation, token = self.invite()
        proof = self.proof(token, self.now)
        self.store.revoke_invitation(self.admin.id, invitation.id, self.now)
        _, fresh = self.invite()
        self.assertNotEqual(fresh, token)
        self.assertIsNone(self.store.register_verified(proof, "hash", self.now))
        self.assertIsNone(
            self.store.register_verified(proof, "hash", self.now, invite_required=True)
        )
        later = self.now + EMAIL_RESEND_SECONDS
        next_proof = self.proof(fresh, later)
        self.assertIsNotNone(
            self.store.register_verified(
                next_proof, "hash", later, invite_required=True
            )
        )


if __name__ == "__main__":
    unittest.main()
