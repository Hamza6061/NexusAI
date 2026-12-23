"""MCP agent through the private chat routes and a real stdio subprocess."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import agent
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
ORIGIN_HEADER = {"Origin": ORIGIN}
ACTIONS = [
    [
        {
            "type": "function_call",
            "name": "convert_units",
            "call_id": "call_mcp",
            "arguments": '{"value":5,"from_unit":"km","to_unit":"m"}',
            "status": "completed",
        },
    ],
    [
        {
            "type": "function_call",
            "name": "calculate",
            "call_id": "call_calc",
            "arguments": '{"expression":"5000*1.2"}',
            "status": "completed",
        }
    ],
    [
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "6000 metres."}],
        }
    ],
]


class McpAgentAPITests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.calls = []
        self.actions = iter(ACTIONS)

        def handler(request):
            payload = json.loads(request.content)
            self.calls.append(payload)
            self.assertFalse(payload["parallel_tool_calls"])
            self.assertTrue(all(t["type"] == "function" for t in payload["tools"]))
            self.assertFalse(payload["store"])
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "output": next(self.actions),
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                },
            )

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="test-key", transport=httpx.MockTransport(handler), **kwargs
            )

        patcher = patch.object(agent, "OpenAIResponsesModel", factory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self, **overrides):
        return Settings(
            **{
                "environment": "testing",
                "data_dir": self.path,
                "cloud_enabled": True,
                "mcp_enabled": True,
                **overrides,
            }
        )

    def test_chat_and_persistence(self):
        with TestClient(create_app(self.settings())) as client:
            self.assertTrue(client.get("/api/v1/chat/capabilities").json()["agent_mcp"])
            headers = {"X-NexusAI-Memory": str(uuid4())}
            conv = client.post(
                "/api/v1/conversations", headers=headers, json={"title": "Agent"}
            ).json()["id"]
            response = client.post(
                "/api/v1/chat",
                headers=headers,
                json={
                    "question": "Convert 5 km to metres then increase by 20%.",
                    "previous_question": "PRIVATE_PREVIOUS",
                    "mode": "agent_mcp",
                    "conversation_id": conv,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data["mode"], "agent_mcp")
            self.assertTrue(data["answered"])
            self.assertEqual(data["agent_model_calls"], 3)
            self.assertEqual(len(data["agent_steps"]), 2)
            self.assertEqual(data["citations"], [])
            self.assertEqual(data["generation"]["input_tokens"], 30)
            self.assertEqual(data["generation"]["output_tokens"], 60)
            self.assertEqual(data["agent_steps"][0]["tool"], "convert_units")
            self.assertEqual(
                json.loads(data["agent_steps"][0]["result"])["converted_value"], 5000
            )
            self.assertEqual(
                json.loads(data["agent_steps"][1]["result"])["value"], 6000
            )
            details = client.get("/api/v1/conversations/" + conv, headers=headers)
            self.assertEqual(
                details.json()["turns"][0]["response"]["agent_steps"],
                data["agent_steps"],
            )
            denied = client.get(
                "/api/v1/conversations/" + conv,
                headers={"X-NexusAI-Memory": str(uuid4())},
            )
            self.assertEqual(denied.status_code, 404)
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(
            all("PRIVATE_PREVIOUS" not in json.dumps(p["input"]) for p in self.calls)
        )
        self.assertEqual(
            json.loads(self.calls[1]["input"][-1]["output"])["status"],
            "completed",
        )
        self.assertEqual(
            json.loads(self.calls[1]["input"][-1]["output"])["result"][
                "converted_value"
            ],
            5000,
        )
        self.assertIn("convert_units", {t["name"] for t in self.calls[0]["tools"]})

    def test_catalog(self):
        with TestClient(create_app(self.settings())) as client:
            response = client.get("/api/v1/chat/tools")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            data = response.json()
            self.assertTrue(data["enabled"])
            self.assertFalse(data["external_connectors_enabled"])
            self.assertTrue(data["mcp_enabled"])
            self.assertEqual(data["mcp_connector"]["transport"], "stdio")
            self.assertEqual(data["max_tool_attempts"], 3)
            self.assertEqual(data["max_model_calls"], 4)
            self.assertEqual(
                {tool["name"] for tool in data["tools"]},
                {"calculate", "describe_numbers", "convert_units"},
            )
            self.assertEqual(self.calls, [])

    def test_disabled_and_invalid_options(self):
        for settings, options, expected in [
            (self.settings(cloud_enabled=False), {}, 503),
            (self.settings(mcp_enabled=False), {}, 503),
            (self.settings(), {"auto_search": True}, 400),
            (self.settings(), {"document_id": str(uuid4())}, 400),
            (self.settings(), {"page_number": 1}, 400),
            (self.settings(), {"save_research": True}, 400),
        ]:
            with (
                self.subTest(options=options),
                TestClient(create_app(settings)) as client,
            ):
                response = client.post(
                    "/api/v1/chat",
                    json={"mode": "agent_mcp", "question": "Calculate.", **options},
                )
                self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(self.calls, [])

    def test_native_mode_cannot_invoke_mcp(self):
        with TestClient(create_app(self.settings())) as client:
            response = client.post(
                "/api/v1/chat",
                json={"mode": "agent_native", "question": "Use MCP."},
            )
            self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("convert_units", {t["name"] for t in self.calls[0]["tools"]})

    def test_disabled_catalog(self):
        with TestClient(create_app(self.settings(mcp_enabled=False))) as client:
            self.assertFalse(
                client.get("/api/v1/chat/capabilities").json()["agent_mcp"]
            )
            data = client.get("/api/v1/chat/tools").json()
            self.assertFalse(data["mcp_enabled"])
            self.assertIsNone(data["mcp_connector"])
            self.assertEqual(len(data["tools"]), 2)
        self.assertEqual(self.calls, [])

    def test_private_account_limits_every_agent_call(self):
        settings = self.settings(
            environment="production",
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
            deployment_requests_per_minute=120,
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            usage_limits_enabled=True,
            usage_cloud_calls_per_day=2,
            usage_input_reservation_tokens=1024,
            usage_input_rate_microusd=1_000_000,
            usage_output_rate_microusd=2_000_000,
            usage_web_rate_microusd=10_000,
        )
        with TestClient(create_app(settings), base_url=ORIGIN) as client:
            self.assertEqual(client.get("/api/v1/chat/tools").status_code, 401)
            client.auth = AUTH
            self.assertEqual(client.get("/api/v1/chat/tools").status_code, 401)
            credentials = {
                "email": "agent@example.test",
                "password": "private testing password",
            }
            self.assertEqual(
                client.post(
                    "/api/v1/accounts/register", json=credentials, headers=ORIGIN_HEADER
                ).status_code,
                201,
            )
            login = client.post(
                "/api/v1/accounts/login", json=credentials, headers=ORIGIN_HEADER
            )
            self.assertEqual(login.status_code, 200, login.text)
            self.assertEqual(client.get("/api/v1/chat/tools").status_code, 409)
            client.headers["X-NexusAI-Workspace"] = login.json()["id"]
            self.assertEqual(client.get("/api/v1/chat/tools").status_code, 200)
            conv = client.post(
                "/api/v1/conversations",
                headers=ORIGIN_HEADER,
                json={"title": "Limited agent"},
            )
            self.assertEqual(conv.status_code, 201, conv.text)
            identifier = conv.json()["id"]
            response = client.post(
                "/api/v1/chat",
                headers=ORIGIN_HEADER,
                json={
                    "mode": "agent_mcp",
                    "question": "Convert and increase the distance.",
                    "conversation_id": identifier,
                },
            )
            self.assertEqual(response.status_code, 429, response.text)
            details = client.get("/api/v1/conversations/" + identifier)
            self.assertEqual(details.json()["turns"], [])
            usage = client.get("/api/v1/usage").json()
            self.assertEqual(usage["daily"]["requests"], 1)
            self.assertEqual(usage["monthly"]["cloud_calls"], 2)
            self.assertEqual(usage["monthly"]["input_tokens"], 20)
            self.assertEqual(usage["monthly"]["output_tokens"], 40)
            self.assertEqual(usage["monthly"]["web_calls"], 0)
        self.assertEqual(len(self.calls), 2)
