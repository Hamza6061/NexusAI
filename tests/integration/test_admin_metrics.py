"""Administrator-only aggregates with real account and metering boundaries."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import agent
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.core.maintenance import maintenance_lock
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel
from nexusai.infrastructure.repositories.account_store import SQLiteAccountStore

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
HEADERS = {"Origin": ORIGIN}
WORKSPACE = "X-NexusAI-Workspace"
PREFIX = "/api/v1/admin/metrics"
PASSWORD = "private evaluation password"


class AdminMetricsTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = Settings(
            environment="production",
            data_dir=self.root,
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
            deployment_requests_per_minute=120,
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            usage_limits_enabled=True,
            administration_enabled=True,
            cloud_enabled=True,
            usage_input_reservation_tokens=1024,
            usage_input_rate_microusd=1_000_000,
            usage_output_rate_microusd=2_000_000,
            usage_web_rate_microusd=10_000,
            usage_cloud_calls_per_day=3,
        )
        setup = self.settings.model_copy(update={"administration_enabled": False})
        with TestClient(create_app(setup), base_url=ORIGIN) as client:
            client.auth = AUTH
            ids = []
            for email in ("admin@example.test", "user@example.test"):
                response = client.post(
                    "/api/v1/accounts/register",
                    headers=HEADERS,
                    json={"email": email, "password": PASSWORD},
                )
                self.assertEqual(response.status_code, 201, response.text)
                ids.append(response.json()["id"])
            self.login(client, "admin@example.test")
            self.assertEqual(client.get(PREFIX).status_code, 404)
        self.admin_id, self.user_id = ids
        with maintenance_lock(self.root, exclusive=True):
            SQLiteAccountStore(
                self.root / "accounts" / "accounts.sqlite3"
            ).operator_role(self.admin_id, "admin", 1000)

    def login(self, client, email):
        client.auth = AUTH
        result = client.post(
            "/api/v1/accounts/login",
            headers=HEADERS,
            json={"email": email, "password": PASSWORD},
        )
        self.assertEqual(result.status_code, 200, result.text)
        client.headers[WORKSPACE] = result.json()["id"]

    def test_metrics_privacy_auth_stream_errors_and_restart(self):
        def call(identifier, expression):
            return [
                {
                    "type": "function_call",
                    "name": "calculate",
                    "call_id": identifier,
                    "arguments": json.dumps({"expression": expression}),
                    "status": "completed",
                }
            ]

        outputs = iter(
            [
                call("PRIVATE_CALL_ONE", "1/0"),
                call("PRIVATE_CALL_TWO", "12*3"),
                [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {"type": "output_text", "text": "PRIVATE_FINAL_ANSWER 36"}
                        ],
                    }
                ],
            ]
        )
        calls = []

        def handler(request):
            calls.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "output": next(outputs),
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                },
            )

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="private-test-key",
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        with patch.object(agent, "OpenAIResponsesModel", factory):
            app = create_app(self.settings)
            with (
                TestClient(app, base_url=ORIGIN) as admin,
                TestClient(app, base_url=ORIGIN) as user,
            ):
                self.assertEqual(admin.get(PREFIX).status_code, 401)
                admin.auth = AUTH
                self.assertEqual(admin.get(PREFIX).status_code, 401)
                self.login(admin, "admin@example.test")
                self.login(user, "user@example.test")
                self.assertEqual(user.get(PREFIX).status_code, 403)
                self.assertEqual(
                    user.get(PREFIX, headers={WORKSPACE: self.admin_id}).status_code,
                    409,
                )
                self.assertEqual(
                    admin.get(PREFIX, headers={WORKSPACE: self.user_id}).status_code,
                    409,
                )
                self.assertIn("Operational metrics", admin.get("/admin").text)
                payload = {
                    "mode": "smart",
                    "question": "Calculate 12*3. PRIVATE_QUESTION",
                }
                result = user.post("/api/v1/chat", headers=HEADERS, json=payload)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["agent_model_calls"], 3)
                self.assertEqual(
                    user.post(
                        "/api/v1/chat", headers=HEADERS, json=payload
                    ).status_code,
                    429,
                )
                stream = user.post("/api/v1/chat/stream", headers=HEADERS, json=payload)
                self.assertEqual(stream.status_code, 200, stream.text)
                self.assertIn("event: error", stream.text)
                self.assertEqual(len(calls), 3)
                user.get("/api/v1/PRIVATE_PATH?token=PRIVATE_QUERY")
                response = admin.get(PREFIX)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                value = response.json()
                self.assertEqual(value["scope"], "process")
                self.assertEqual(value["http"]["chat"]["requests"], 2)
                self.assertEqual(value["http"]["chat"]["outcomes"]["2xx"], 1)
                self.assertEqual(value["http"]["chat"]["outcomes"]["4xx"], 1)
                self.assertEqual(value["http"]["chat"]["rate_limited"], 1)
                self.assertEqual(value["http"]["chat_stream"]["outcomes"]["2xx"], 1)
                self.assertEqual(value["chat_stream_errors"], 1)
                self.assertEqual(
                    value["agent"]["agent_native"],
                    {"results": 1, "model_calls": 3, "tool_attempts": 2},
                )
                self.assertEqual(
                    value["tools"]["calculate"], {"completed": 1, "rejected": 1}
                )
                self.assertEqual(value["routing"]["computation_intent"], 1)
                self.assertEqual(value["chat"]["agent_native"]["answered"], 1)
                for private in (
                    "PRIVATE_",
                    "admin@example.test",
                    "user@example.test",
                    PASSWORD,
                    self.admin_id,
                    self.user_id,
                    AUTH[1],
                ):
                    self.assertNotIn(private, response.text)
                before = value["http"]
                self.assertEqual(admin.get(PREFIX).json()["http"], before)
            with TestClient(create_app(self.settings), base_url=ORIGIN) as admin:
                self.login(admin, "admin@example.test")
                value = admin.get(PREFIX).json()
                self.assertEqual(value["http"]["chat"]["requests"], 0)
                self.assertEqual(value["agent"]["agent_native"]["results"], 0)
                self.assertEqual(
                    admin.get("/api/v1/admin/overview").json()["usage"]["monthly"][
                        "cloud_calls"
                    ],
                    3,
                )

    def test_successful_stream_counts_result_once(self):
        outputs = iter(
            [
                [
                    {
                        "type": "function_call",
                        "name": "calculate",
                        "call_id": "call_one",
                        "arguments": json.dumps({"expression": "2+2"}),
                        "status": "completed",
                    }
                ],
                [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "4"}],
                    }
                ],
            ]
        )

        def handler(request):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "output": next(outputs),
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                },
            )

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="private-test-key",
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        with patch.object(agent, "OpenAIResponsesModel", factory):
            with TestClient(create_app(self.settings), base_url=ORIGIN) as client:
                self.login(client, "admin@example.test")
                response = client.post(
                    "/api/v1/chat/stream",
                    headers=HEADERS,
                    json={"mode": "agent_native", "question": "Calculate 2+2."},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("event: result", response.text)
                value = client.get(PREFIX).json()
                self.assertEqual(value["http"]["chat_stream"]["outcomes"]["2xx"], 1)
                self.assertEqual(value["http"]["chat"]["requests"], 0)
                self.assertEqual(value["chat_stream_errors"], 0)
                self.assertEqual(
                    value["agent"]["agent_native"],
                    {
                        "results": 1,
                        "model_calls": 2,
                        "tool_attempts": 1,
                    },
                )
                self.assertEqual(value["tools"]["calculate"]["completed"], 1)
