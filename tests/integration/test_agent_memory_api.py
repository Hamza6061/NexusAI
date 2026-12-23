"""Exercise persistent, opt-in agent memory through real chat and model adapters."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import agent, cloud_chat
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def final(text):
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text}],
    }


def call(name, identifier, arguments):
    return {
        "type": "function_call",
        "name": name,
        "call_id": identifier,
        "arguments": json.dumps(arguments),
        "status": "completed",
    }


class AgentMemoryAPITests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.calls = []
        self.actions = iter(())

        def handler(request):
            self.calls.append(json.loads(request.content))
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

        for module in (agent, cloud_chat):
            patcher = patch.object(module, "OpenAIResponsesModel", factory)
            patcher.start()
            self.addCleanup(patcher.stop)

    def settings(self, **overrides):
        return Settings(
            **{
                "environment": "testing",
                "data_dir": self.path,
                "cloud_enabled": True,
                "web_search_enabled": True,
                "mcp_enabled": True,
                **overrides,
            }
        )

    def new_conversation(self, client, headers):
        response = client.post(
            "/api/v1/conversations", json={"title": "Agent memory"}, headers=headers
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def send(self, client, headers, identifier, question, **overrides):
        response = client.post(
            "/api/v1/chat",
            headers=headers,
            json={
                "conversation_id": identifier,
                "mode": "smart",
                "agent_memory": True,
                "question": question,
                **overrides,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_mcp_followup_persists_after_restart_without_replaying_protocol(self):
        self.actions = iter(
            [
                [
                    {
                        "type": "reasoning",
                        "id": "rs_old",
                        "summary": [],
                        "encrypted_content": "OPAQUE_OLD_PROVIDER_STATE",
                    },
                    call(
                        "convert_units",
                        "old_mcp_call",
                        {"value": 12, "from_unit": "km", "to_unit": "m"},
                    ),
                ],
                [final("12,000 metres.")],
                [call("calculate", "new_calc_call", {"expression": "12000*1.15"})],
                [final("13,800 metres.")],
            ]
        )
        headers = {"X-NexusAI-Memory": str(uuid4())}
        question = "Convert 12 kilometres to metres"
        with TestClient(create_app(self.settings())) as client:
            self.assertTrue(
                client.get("/api/v1/chat/capabilities").json()["agent_memory"]
            )
            identifier = self.new_conversation(client, headers)
            first = self.send(client, headers, identifier, question)
            self.assertEqual(first["mode"], "agent_mcp")
            self.assertEqual(
                first["agent_memory"], {"prior_turns": 0, "prior_tool_results": 0}
            )
            self.assertEqual(
                json.loads(first["agent_steps"][0]["result"])["converted_value"],
                12000,
            )
        with TestClient(create_app(self.settings())) as client:
            second = self.send(
                client,
                headers,
                identifier,
                "Increase that result by 15%",
                previous_question="UNVERIFIED_BROWSER_HINT",
            )
            self.assertEqual(second["routing"]["reason"], "agent_followup")
            self.assertEqual(second["mode"], "agent_mcp")
            self.assertEqual(
                second["agent_memory"], {"prior_turns": 1, "prior_tool_results": 1}
            )
            self.assertEqual(second["agent_model_calls"], 2)
            self.assertEqual(len(second["agent_steps"]), 1)
            self.assertAlmostEqual(
                json.loads(second["agent_steps"][0]["result"])["value"], 13800
            )
            stored = client.get(
                f"/api/v1/conversations/{identifier}", headers=headers
            ).json()
            self.assertEqual(
                stored["turns"][1]["response"]["agent_memory"], second["agent_memory"]
            )
            self.assertNotIn("OPAQUE_OLD_PROVIDER_STATE", json.dumps(stored))
            deleted = client.delete(
                f"/api/v1/conversations/{identifier}", headers=headers
            )
            self.assertEqual(deleted.status_code, 200)
            missing = client.post(
                "/api/v1/chat",
                headers=headers,
                json={
                    "mode": "smart",
                    "question": "Increase that result",
                    "agent_memory": True,
                    "conversation_id": identifier,
                },
            )
            self.assertEqual(missing.status_code, 404)
        self.assertEqual(len(self.calls), 4)
        initial_followup = self.calls[2]["input"]
        self.assertEqual(len(initial_followup), 1)
        data = json.loads(initial_followup[0]["content"][0]["text"])
        self.assertEqual(data["question"], "Increase that result by 15%")
        self.assertEqual(data["prior_agent_turns"][0]["question"], question)
        self.assertEqual(
            json.loads(data["prior_agent_turns"][0]["tool_records"][0]["result"])[
                "converted_value"
            ],
            12000,
        )
        for request in self.calls[2:]:
            serialized = json.dumps(request)
            self.assertNotIn("old_mcp_call", serialized)
            self.assertNotIn("OPAQUE_OLD_PROVIDER_STATE", serialized)
            self.assertNotIn("UNVERIFIED_BROWSER_HINT", serialized)
            self.assertFalse(request["store"])
        self.assertEqual(self.calls[3]["input"][-1]["call_id"], "new_calc_call")

    def test_opt_in_scope_and_chain_boundaries(self):
        self.actions = iter([[final("Answer")]] * 8)
        headers = {"X-NexusAI-Memory": str(uuid4())}
        with TestClient(create_app(self.settings())) as client:
            cid = self.new_conversation(client, headers)

            def ask(question, **options):
                return self.send(
                    client,
                    headers,
                    cid,
                    question,
                    mode=options.pop("mode", "agent_native"),
                    **options,
                )

            self.assertIsNone(ask("LEGACY_PRIVATE", agent_memory=False)["agent_memory"])
            self.assertEqual(ask("First")["agent_memory"]["prior_turns"], 0)
            self.assertEqual(ask("Second")["agent_memory"]["prior_turns"], 1)
            self.assertIsNone(ask("OFF_PRIVATE", agent_memory=False)["agent_memory"])
            self.assertEqual(ask("Third")["agent_memory"]["prior_turns"], 0)
            # A web/general route cannot receive the opted-in agent records.
            self.assertIsNone(ask("Explain AI", mode="smart")["agent_memory"])
            self.assertEqual(ask("Fourth")["agent_memory"]["prior_turns"], 0)
            # Switching agent capability also starts a new memory chain.
            self.assertEqual(
                ask("New MCP task", mode="agent_mcp")["agent_memory"]["prior_turns"], 0
            )
            stranger = client.post(
                "/api/v1/chat",
                headers={"X-NexusAI-Memory": str(uuid4())},
                json={
                    "mode": "agent_native",
                    "question": "Tell me the answer",
                    "agent_memory": True,
                    "conversation_id": cid,
                },
            )
            self.assertEqual(stranger.status_code, 404)
        self.assertEqual(len(self.calls), 8)
        for index in (1, 2, 4, 5, 6, 7):
            self.assertNotIn("LEGACY_PRIVATE", json.dumps(self.calls[index]))
        for index in (4, 5, 6, 7):
            self.assertNotIn("OFF_PRIVATE", json.dumps(self.calls[index]))
        self.assertNotIn("prior_agent_turns", json.dumps(self.calls[5]))
        self.assertNotIn("Third", json.dumps(self.calls[5]))

    def test_invalid_flags_and_stream_cannot_bypass_conversation_requirement(self):
        with TestClient(create_app(self.settings())) as client:
            headers = {"X-NexusAI-Memory": str(uuid4())}
            cid = self.new_conversation(client, headers)
            for mode, conversation_id in (
                ("smart", None),
                ("agent_native", None),
                ("general", cid),
                ("web", cid),
            ):
                with self.subTest(mode=mode):
                    response = client.post(
                        "/api/v1/chat",
                        headers=headers,
                        json={
                            "mode": mode,
                            "question": "Hello",
                            "agent_memory": True,
                            "conversation_id": conversation_id,
                        },
                    )
                    self.assertEqual(response.status_code, 400)
            stream = client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={
                    "mode": "general",
                    "question": "Hello",
                    "agent_memory": True,
                    "conversation_id": cid,
                },
            )
            self.assertIn("event: error", stream.text)
            self.assertIn("invalid_input", stream.text)
        self.assertEqual(self.calls, [])

    def test_authenticated_accounts_and_usage_are_isolated(self):
        self.actions = iter([[final("Answer")]] * 3)
        origin = "https://nexus.example"
        auth = ("nexus", "A" * 43)
        headers = {"Origin": origin}
        settings = self.settings(
            environment="production",
            deployment_origin=origin,
            deployment_token=SecretStr(auth[1]),
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            usage_limits_enabled=True,
            usage_requests_per_day=2,
            usage_input_reservation_tokens=1024,
            usage_input_rate_microusd=1_000_000,
            usage_output_rate_microusd=2_000_000,
            usage_web_rate_microusd=10_000,
        )

        def login(client, email):
            client.auth = auth
            credentials = {"email": email, "password": "private testing password"}
            self.assertEqual(
                client.post(
                    "/api/v1/accounts/register", headers=headers, json=credentials
                ).status_code,
                201,
            )
            response = client.post(
                "/api/v1/accounts/login", headers=headers, json=credentials
            )
            self.assertEqual(response.status_code, 200, response.text)
            client.headers["X-NexusAI-Workspace"] = response.json()["id"]

        app = create_app(settings)
        with (
            TestClient(app, base_url=origin) as alice,
            TestClient(app, base_url=origin) as bob,
        ):
            login(alice, "alice@example.test")
            login(bob, "bob@example.test")
            cid = self.new_conversation(alice, headers)
            self.send(alice, headers, cid, "ALICE_AGENT_ONLY", mode="agent_native")
            first_bob = self.new_conversation(bob, headers)
            result = self.send(bob, headers, first_bob, "BOB_TASK", mode="agent_native")
            self.assertEqual(result["agent_memory"]["prior_turns"], 0)
            result = self.send(alice, headers, cid, "Second", mode="agent_native")
            self.assertEqual(result["agent_memory"]["prior_turns"], 1)
            denied = alice.post(
                "/api/v1/chat",
                headers=headers,
                json={
                    "mode": "agent_native",
                    "question": "More",
                    "agent_memory": True,
                    "conversation_id": cid,
                },
            )
            self.assertEqual(denied.status_code, 429)
            denied = bob.post(
                "/api/v1/chat",
                headers=headers,
                json={
                    "mode": "agent_native",
                    "question": "More",
                    "agent_memory": True,
                    "conversation_id": cid,
                },
            )
            self.assertEqual(denied.status_code, 404)
            self.assertEqual(
                alice.get("/api/v1/usage").json()["daily"]["cloud_calls"], 2
            )
            self.assertEqual(bob.get("/api/v1/usage").json()["daily"]["cloud_calls"], 1)
        self.assertEqual(len(self.calls), 3)
        self.assertNotIn("ALICE_AGENT_ONLY", json.dumps(self.calls[1]))
        self.assertIn("ALICE_AGENT_ONLY", json.dumps(self.calls[2]))
        self.assertNotIn("BOB_TASK", json.dumps(self.calls[2]))
