"""Owner-protected enrollment policy with synthetic email delivery."""

import tempfile
import unittest
from pathlib import Path
from time import time

from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from nexusai.api.main import create_app
from nexusai.application.services.passwords import hash_password
from nexusai.core.config import Settings
from nexusai.infrastructure.repositories.account_store import SQLiteAccountStore

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
PASSWORD = "synthetic long password"
ACCOUNTS = "/api/v1/accounts"
INVITATIONS = "/api/v1/admin/invitations"
HEADERS = {"Origin": ORIGIN}


class CaptureSender:
    def __init__(self):
        self.codes = []

    def send_code(self, email, purpose, code, expires_in_seconds):
        self.codes.append((email, purpose, code, expires_in_seconds))

    def send_reset_notice(self, email):
        pass


class RegistrationControlsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.store = SQLiteAccountStore(self.path / "accounts" / "accounts.sqlite3")
        self.digest = hash_password(PASSWORD)
        now = int(time())
        self.admin = self.store.register("admin@example.com", self.digest, now)
        self.store.operator_role(self.admin.id, "admin", now)
        self.user = self.store.register("user@example.com", self.digest, now)
        self.sender = CaptureSender()

    def client(self, mode, *, email=True):
        settings = Settings(
            environment="production",
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            usage_limits_enabled=True,
            administration_enabled=True,
            account_email_enabled=email,
            registration_mode=mode,
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
            deployment_requests_per_minute=120,
            deployment_requests_per_day=5000,
            data_dir=self.path,
        )
        app = create_app(settings, account_email_sender=self.sender if email else None)
        client = TestClient(app, base_url=ORIGIN)
        client.auth = AUTH
        return client

    def post(self, client, path, data, headers=None):
        return client.post(path, json=data, headers=headers or HEADERS)

    def login(self, client, account):
        response = self.post(
            client,
            ACCOUNTS + "/login",
            {"email": account.email, "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        return {**HEADERS, "X-NexusAI-Workspace": account.id}

    def test_settings_require_private_email_and_administration(self):
        with self.assertRaises(ValidationError):
            Settings(registration_mode="closed")
        with self.assertRaises(ValidationError):
            Settings(registration_mode="invitation")
        with self.assertRaises(ValidationError):
            self.client("invitation", email=False)

    def test_closed_mode_blocks_all_registration_but_preserves_login(self):
        code = self.store.issue_email_code(
            "pending@example.com", "register", int(time())
        )
        self.assertIsNotNone(code)
        with self.client("closed") as client:
            self.assertEqual(
                client.get(ACCOUNTS + "/capabilities").json(),
                {"email_lifecycle_enabled": True, "registration_mode": "closed"},
            )
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/register",
                    {"email": "pending@example.com", "password": PASSWORD},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/email/register/request",
                    {"email": "pending@example.com"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/email/register/complete",
                    {"code": code, "password": PASSWORD},
                ).status_code,
                403,
            )
            self.assertIsNone(self.store.credentials("pending@example.com"))
            self.assertEqual(self.sender.codes, [])
            headers = self.login(client, self.user)
            self.assertEqual(client.get(ACCOUNTS + "/me").status_code, 200)
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/email/reset/request",
                    {"email": self.user.email},
                ).status_code,
                202,
            )
            self.assertEqual(client.get(INVITATIONS, headers=headers).status_code, 403)

    def test_invitation_admin_boundary_and_verified_enrollment(self):
        email = "invitee@example.com"
        with self.client("invitation") as client:
            self.assertEqual(client.get(INVITATIONS).status_code, 401)
            user_headers = self.login(client, self.user)
            self.assertEqual(
                self.post(
                    client, INVITATIONS, {"email": email}, user_headers
                ).status_code,
                403,
            )
            admin_headers = self.login(client, self.admin)
            self.assertEqual(client.get(INVITATIONS, headers=HEADERS).status_code, 409)
            self.assertEqual(
                self.post(
                    client,
                    INVITATIONS,
                    {"email": email},
                    {"X-NexusAI-Workspace": self.admin.id},
                ).status_code,
                403,
            )
            response = self.post(
                client, INVITATIONS, {"email": email.upper()}, admin_headers
            )
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.headers["cache-control"], "no-store")
            issued = response.json()
            token = issued["code"]
            invitation = issued["invitation"]
            self.assertEqual(invitation["email"], email)
            self.assertEqual(len(token), 43)
            listing = client.get(INVITATIONS, headers=admin_headers)
            self.assertEqual(listing.json()["invitations"], [invitation])
            self.assertNotIn(token, listing.text)
            self.assertEqual(
                self.post(
                    client, INVITATIONS, {"email": email}, admin_headers
                ).status_code,
                409,
            )
            self.assertNotIn(token.encode(), self.store.path.read_bytes())
            self.assertEqual(
                self.post(client, ACCOUNTS + "/logout", {}).status_code, 204
            )
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/register",
                    {"email": email, "password": PASSWORD},
                ).status_code,
                409,
            )
            for payload in (
                {"email": email},
                {"email": email, "invitation": "B" * 43},
                {"email": "wrong@example.com", "invitation": token},
            ):
                denied = self.post(
                    client, ACCOUNTS + "/email/register/request", payload
                )
                self.assertEqual((denied.status_code, denied.content), (202, b""))
            self.assertEqual(self.sender.codes, [])
            requested = self.post(
                client,
                ACCOUNTS + "/email/register/request",
                {"email": email, "invitation": token},
            )
            self.assertEqual((requested.status_code, requested.content), (202, b""))
            self.assertEqual(len(self.sender.codes), 1)
            proof = self.sender.codes[0][2]
            completion = {"code": proof, "password": PASSWORD}
            completed = self.post(
                client, ACCOUNTS + "/email/register/complete", completion
            )
            self.assertEqual(completed.status_code, 201)
            self.assertEqual(completed.json()["email"], email)
            account = self.store.credentials(email).account
            self.assertEqual(account.role, "user")
            self.assertEqual(account.quotas.overrides(), {})
            self.assertEqual(client.get(ACCOUNTS + "/me").status_code, 401)
            replay = self.post(
                client, ACCOUNTS + "/email/register/complete", completion
            )
            self.assertEqual(replay.status_code, 400)
            admin_headers = self.login(client, self.admin)
            self.assertEqual(
                client.get(INVITATIONS, headers=admin_headers).json()["invitations"], []
            )
            audit = client.get("/api/v1/admin/audit", headers=admin_headers).text
            self.assertIn("consume_invitation", audit)
            self.assertNotIn(token, audit)

    def test_revocation_invalidates_delivered_proof(self):
        email = "revoked@example.com"
        with self.client("invitation") as client:
            admin_headers = self.login(client, self.admin)
            issued = self.post(
                client, INVITATIONS, {"email": email}, admin_headers
            ).json()
            self.post(
                client,
                ACCOUNTS + "/email/register/request",
                {"email": email, "invitation": issued["code"]},
            )
            proof = self.sender.codes[-1][2]
            revoke = INVITATIONS + "/" + issued["invitation"]["id"] + "/revoke"
            self.assertEqual(
                self.post(client, revoke, {}, admin_headers).status_code, 204
            )
            self.assertEqual(
                self.post(
                    client,
                    ACCOUNTS + "/email/register/complete",
                    {"code": proof, "password": PASSWORD},
                ).status_code,
                400,
            )
            self.assertIsNone(self.store.credentials(email))
            # Relaxing the configured policy must not revive this bound proof.
        self.assertIsNone(self.store.register_verified(proof, self.digest, int(time())))

    def test_owner_mode_disallows_issuing_invites(self):
        with self.client("owner", email=False) as client:
            admin_headers = self.login(client, self.admin)
            self.assertEqual(
                self.post(
                    client, INVITATIONS, {"email": "pilot@example.com"}, admin_headers
                ).status_code,
                409,
            )
            self.assertEqual(
                client.get(INVITATIONS, headers=admin_headers).status_code, 200
            )


if __name__ == "__main__":
    unittest.main()
