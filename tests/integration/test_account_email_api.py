"""The email lifecycle remains private and uses a fake delivery adapter."""

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.repositories.account_store import SQLiteAccountStore

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
PREFIX = "/api/v1/accounts"
HEADERS = {"Origin": ORIGIN}
PASSWORD = "synthetic long password"
REPLACEMENT = "new synthetic password"


class CaptureSender:
    def __init__(self):
        self.codes = []
        self.notices = []

    def send_code(self, email, purpose, code, expires_in_seconds):
        self.codes.append((email, purpose, code, expires_in_seconds))

    def send_reset_notice(self, email):
        self.notices.append(email)


class FailingSender(CaptureSender):
    def send_code(self, email, purpose, code, expires_in_seconds):
        raise RuntimeError("sensitive fake provider error " + code)


class AccountEmailAPITests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.sender = CaptureSender()

    def settings(self, *, enabled=True):
        return Settings(
            environment="production",
            data_dir=self.path,
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            account_email_enabled=enabled,
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
            deployment_requests_per_minute=120,
            deployment_requests_per_day=5000,
        )

    def client(self, *, enabled=True, sender=None):
        app = create_app(
            self.settings(enabled=enabled),
            account_email_sender=(sender or self.sender) if enabled else None,
        )
        return TestClient(app, base_url=ORIGIN)

    def post(self, client, path, data):
        return client.post(PREFIX + path, headers=HEADERS, json=data)

    def test_disabled_feature_and_injection_are_fail_closed(self):
        with self.assertRaises(ValidationError):
            Settings(account_email_enabled=True)
        with self.assertRaisesRegex(ValueError, "explicit enabled sender"):
            create_app(self.settings())
        with self.assertRaisesRegex(ValueError, "explicit enabled sender"):
            create_app(self.settings(enabled=False), account_email_sender=self.sender)
        with self.client(enabled=False) as client:
            client.auth = AUTH
            response = self.post(
                client, "/email/register/request", {"email": "pilot@example.com"}
            )
            self.assertEqual(response.status_code, 404)
            self.assertEqual(self.sender.codes, [])
            self.assertFalse((self.path / "accounts").exists())
            # The existing private-pilot flow still works with the feature disabled.
            response = self.post(
                client,
                "/register",
                {"email": "legacy@example.com", "password": PASSWORD},
            )
            self.assertEqual(response.status_code, 201)

    def test_capabilities_are_owner_protected_and_do_not_create_accounts(self):
        for enabled in (False, True):
            with self.client(enabled=enabled) as client:
                self.assertEqual(client.get(PREFIX + "/capabilities").status_code, 401)
                client.auth = AUTH
                response = client.get(PREFIX + "/capabilities")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json(),
                    {"email_lifecycle_enabled": enabled, "registration_mode": "owner"},
                )
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(
                    client.get(
                        PREFIX + "/capabilities",
                        headers={"Origin": "https://untrusted.invalid"},
                    ).status_code,
                    403,
                )
                self.assertFalse((self.path / "accounts").exists())
                self.assertEqual(self.sender.codes, [])

    def test_owner_and_origin_protection(self):
        with self.client() as client:
            data = {"email": "pilot@example.com"}
            for path in ("/email/register/request", "/email/reset/request"):
                self.assertEqual(self.post(client, path, data).status_code, 401)
            for path in ("/email/register/complete", "/email/reset/complete"):
                self.assertEqual(
                    self.post(
                        client, path, {"code": "a" * 43, "password": PASSWORD}
                    ).status_code,
                    401,
                )
            client.auth = AUTH
            response = client.post(PREFIX + "/email/register/request", json=data)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(self.sender.codes, [])
            self.assertFalse((self.path / "accounts").exists())

    def test_verified_registration_and_password_reset_lifecycle(self):
        email = "pilot@example.com"
        credentials = {"email": email, "password": PASSWORD}
        with self.client() as client:
            client.auth = AUTH
            self.assertEqual(
                self.post(client, "/register", credentials).status_code, 409
            )
            request = self.post(
                client, "/email/register/request", {"email": email.upper()}
            )
            self.assertEqual(request.status_code, 202)
            self.assertEqual(request.content, b"")
            self.assertEqual(request.headers["cache-control"], "no-store")
            self.assertEqual(len(self.sender.codes), 1)
            recipient, purpose, registration_code, ttl = self.sender.codes[0]
            self.assertEqual((recipient, purpose, ttl), (email, "register", 900))
            self.assertNotIn(registration_code, request.text)
            store = SQLiteAccountStore(self.path / "accounts" / "accounts.sqlite3")
            self.assertIsNone(store.credentials(email))
            self.assertEqual(self.post(client, "/login", credentials).status_code, 401)
            data = {"code": registration_code, "password": PASSWORD}
            self.assertEqual(
                self.post(client, "/email/reset/complete", data).status_code, 400
            )
            registered = self.post(client, "/email/register/complete", data)
            self.assertEqual(registered.status_code, 201, registered.text)
            self.assertEqual(registered.json()["email"], email)
            self.assertNotIn("set-cookie", registered.headers)
            self.assertEqual(client.get(PREFIX + "/me").status_code, 401)
            self.assertEqual(
                self.post(client, "/email/register/complete", data).status_code, 400
            )
            self.assertEqual(self.post(client, "/login", credentials).status_code, 200)
            self.assertEqual(client.get(PREFIX + "/me").status_code, 200)
            unknown = self.post(
                client, "/email/reset/request", {"email": "unknown@example.com"}
            )
            self.assertEqual(unknown.status_code, 202)
            self.assertEqual(len(self.sender.codes), 1)
            requested = self.post(client, "/email/reset/request", {"email": email})
            self.assertEqual(
                (requested.status_code, requested.content),
                (unknown.status_code, unknown.content),
            )
            reset_code = self.sender.codes[-1][2]
            self.assertEqual(self.sender.codes[-1][:2], (email, "reset"))
            self.assertNotIn(reset_code, requested.text)
            # Requesting a reset does not change the active account/session.
            self.assertEqual(client.get(PREFIX + "/me").status_code, 200)
            reset_data = {"code": reset_code, "password": REPLACEMENT}
            self.assertEqual(
                self.post(client, "/email/reset/complete", reset_data).status_code, 204
            )
            self.assertEqual(self.sender.notices, [email])
            self.assertEqual(client.get(PREFIX + "/me").status_code, 401)
            self.assertEqual(client.get("/", follow_redirects=False).status_code, 303)
            self.assertEqual(
                self.post(client, "/email/reset/complete", reset_data).status_code, 400
            )
            self.assertEqual(self.post(client, "/login", credentials).status_code, 401)
            self.assertEqual(
                self.post(
                    client, "/login", {**credentials, "password": REPLACEMENT}
                ).status_code,
                200,
            )
            self.assertNotIn(reset_code.encode(), store.path.read_bytes())

    def test_delivery_failure_does_not_expose_provider_error_or_email_existence(self):
        sender = FailingSender()
        with self.client(sender=sender) as client:
            client.auth = AUTH
            with self.assertLogs(
                "nexusai.api.routes.accounts", level="WARNING"
            ) as logs:
                response = self.post(
                    client, "/email/register/request", {"email": "pilot@example.com"}
                )
            self.assertEqual((response.status_code, response.content), (202, b""))
            self.assertEqual(
                logs.output,
                [
                    "WARNING:nexusai.api.routes.accounts:Account email delivery could not be confirmed."
                ],
            )
            self.assertNotIn("pilot@example.com", str(logs.output))
            repeat = self.post(
                client, "/email/register/request", {"email": "pilot@example.com"}
            )
            self.assertEqual((repeat.status_code, repeat.content), (202, b""))

    def test_invalid_payloads_are_not_echoed(self):
        with self.client() as client:
            client.auth = AUTH
            response = self.post(
                client,
                "/email/reset/complete",
                {"code": "private-invalid-code", "password": "private-short"},
            )
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private-invalid-code", response.text)
            self.assertNotIn("private-short", response.text)


if __name__ == "__main__":
    unittest.main()
