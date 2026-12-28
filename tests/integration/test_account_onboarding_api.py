"""First-use guidance respects the private deployment and account boundary."""

import tempfile
import unittest
from pathlib import Path
from time import time

from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api.main import create_app
from nexusai.application.services.passwords import hash_password
from nexusai.core.config import Settings
from nexusai.infrastructure.repositories.account_store import SQLiteAccountStore

ORIGIN = "https://nexus.example"
TOKEN = "A" * 43
PASSWORD = "synthetic long password"
BASE = "/api/v1/accounts"


class OnboardingAPITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        store = SQLiteAccountStore(self.path / "accounts" / "accounts.sqlite3")
        digest = hash_password(PASSWORD)
        self.alice = store.register("alice@example.com", digest, int(time()))
        self.bob = store.register("bob@example.com", digest, int(time()))

    def client(self, *, isolated=True):
        app = create_app(
            Settings(
                environment="production",
                private_accounts_enabled=True,
                tenant_workspaces_enabled=isolated,
                registration_mode="closed",
                deployment_origin=ORIGIN,
                deployment_token=SecretStr(TOKEN),
                deployment_requests_per_minute=120,
                deployment_requests_per_day=5000,
                data_dir=self.path,
            )
        )
        return TestClient(app, base_url=ORIGIN)

    def test_onboarding_boundary_and_persistence(self):
        for isolated in (True, False):
            with (
                self.subTest(isolated=isolated),
                self.client(isolated=isolated) as client,
            ):
                self.assertEqual(client.get(BASE + "/onboarding").status_code, 401)
                client.auth = ("nexus", TOKEN)
                self.assertEqual(client.get(BASE + "/onboarding").status_code, 401)
                login = client.post(
                    BASE + "/login",
                    json={"email": self.alice.email, "password": PASSWORD},
                    headers={"Origin": ORIGIN},
                )
                self.assertEqual(login.status_code, 200)
                headers = {
                    "Origin": ORIGIN,
                    "X-NexusAI-Workspace": self.alice.id,
                }
                foreign = {**headers, "X-NexusAI-Workspace": self.bob.id}
                self.assertEqual(client.get(BASE + "/onboarding").status_code, 409)
                self.assertEqual(
                    client.get(BASE + "/onboarding", headers=foreign).status_code, 409
                )
                self.assertEqual(
                    client.post(
                        BASE + "/onboarding/complete", headers=foreign
                    ).status_code,
                    409,
                )
                result = client.get(BASE + "/onboarding", headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers["cache-control"], "no-store")
                # The introduction persists across app recreation.
                self.assertEqual(result.json(), {"pending": isolated})
                self.assertEqual(
                    client.post(
                        BASE + "/onboarding/complete",
                        headers={"X-NexusAI-Workspace": self.alice.id},
                    ).status_code,
                    403,
                )
                result = client.post(BASE + "/onboarding/complete", headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json(), {"pending": False})
                self.assertEqual(
                    client.get(BASE + "/onboarding", headers=headers).json(),
                    {"pending": False},
                )
                login = client.post(
                    BASE + "/login",
                    json={"email": self.bob.email, "password": PASSWORD},
                    headers={"Origin": ORIGIN},
                )
                self.assertEqual(login.status_code, 200)
                self.assertEqual(
                    client.post(
                        BASE + "/onboarding/complete", headers=headers
                    ).status_code,
                    409,
                )
                self.assertEqual(
                    client.get(BASE + "/onboarding", headers=foreign).json(),
                    {"pending": True},
                )
