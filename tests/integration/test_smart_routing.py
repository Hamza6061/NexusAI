"""Smart routing dispatches once, keeps scope and stores the resolved mode."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api import cloud_chat
from nexusai.api.main import create_app
from nexusai.api.routes import assistant
from nexusai.api.schemas.assistant import ChatResponse
from nexusai.core.config import Settings
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


class TestSmartRouting(TestCase):
    def test_dispatch_and_memory_scope(self):
        seen = []

        def dispatch(request, payload, *, history=()):
            seen.append((payload, history))
            return ChatResponse(
                mode=payload.mode,
                status="answered",
                answered=True,
                answer="Example reply",
                citations=(),
                citation_count=0,
                web_results=(),
                generation=None,
                retrieval_ms=0,
                elapsed_ms=1,
            )

        with TemporaryDirectory() as directory:
            settings = Settings(
                environment="testing",
                data_dir=Path(directory),
                cloud_enabled=True,
                web_search_enabled=True,
                mcp_enabled=True,
            )
            owner = {"X-NexusAI-Memory": str(uuid4())}
            with (
                TestClient(create_app(settings)) as client,
                patch.object(assistant, "_answer_once", side_effect=dispatch),
            ):
                identifier = client.post(
                    "/api/v1/conversations", headers=owner, json={"title": "Smart"}
                ).json()["id"]

                def send(question, **options):
                    response = client.post(
                        "/api/v1/chat",
                        headers=owner,
                        json={
                            "question": question,
                            "mode": "smart",
                            "conversation_id": identifier,
                            **options,
                        },
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()

                self.assertTrue(client.get("/api/v1/chat/capabilities").json()["smart"])
                private = "My private project is Alpha."
                self.assertEqual(send(private)["mode"], "general")
                docs = send("Search the web", document_id=str(uuid4()))
                self.assertEqual(docs["mode"], "documents")
                self.assertEqual(docs["routing"]["reason"], "document_selection")
                self.assertEqual(seen[-1][1], ())
                web = send(
                    "Find five recent AI developments", previous_question="Private hint"
                )
                self.assertEqual(web["mode"], "web")
                self.assertEqual(seen[-1][1], ())
                self.assertIsNone(seen[-1][0].previous_question)
                send("Search the web for updates")
                self.assertEqual(
                    [item["question"] for item in seen[-1][1]],
                    ["Find five recent AI developments"],
                )
                follow = send("Explain the second development")
                self.assertEqual(follow["mode"], "general")
                self.assertEqual(
                    [item["question"] for item in seen[-1][1]],
                    [
                        private,
                        "Find five recent AI developments",
                        "Search the web for updates",
                    ],
                )
                self.assertEqual(send("Calculate 5 + 2")["mode"], "agent_native")
                self.assertEqual(seen[-1][1], ())
                self.assertEqual(send("Convert 5 km to m")["mode"], "agent_mcp")
                self.assertEqual(seen[-1][1], ())
                self.assertEqual(send("Hello", mode="general")["routing"], None)
                detail = client.get(
                    "/api/v1/conversations/" + identifier, headers=owner
                ).json()
                self.assertEqual(
                    [turn["mode"] for turn in detail["turns"]],
                    [
                        "general",
                        "documents",
                        "web",
                        "web",
                        "general",
                        "agent_native",
                        "agent_mcp",
                        "general",
                    ],
                )
                self.assertEqual(
                    detail["turns"][6]["response"]["routing"]["mode"], "agent_mcp"
                )
                self.assertEqual(len(seen), 8)

    def test_disabled_and_conflicting_modes_fail_before_dispatch(self):
        with TemporaryDirectory() as directory:
            settings = Settings(
                environment="testing",
                data_dir=Path(directory),
                cloud_enabled=False,
                web_search_enabled=False,
                mcp_enabled=False,
            )
            with (
                TestClient(create_app(settings)) as client,
                patch.object(assistant, "_answer_once") as dispatch,
            ):
                cases = (
                    ({"question": "Search the web"}, "external_search_unavailable"),
                    ({"question": "Use MCP"}, "model_unavailable"),
                    ({"question": "Use calculator"}, "model_unavailable"),
                    ({"question": "Hello", "auto_search": True}, "invalid_input"),
                    ({"question": "Hello", "save_research": True}, "invalid_input"),
                )
                for data, code in cases:
                    with self.subTest(data=data):
                        response = client.post(
                            "/api/v1/chat", json={"mode": "smart", **data}
                        )
                        self.assertGreaterEqual(response.status_code, 400)
                        self.assertEqual(response.json()["code"], code)
                dispatch.assert_not_called()

    def test_actual_cloud_dispatch_and_stream_result(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            calls.append(payload)
            part = {"type": "output_text", "text": "Example reply"}
            if payload.get("tools"):
                part["annotations"] = [
                    {
                        "type": "url_citation",
                        "url": "https://example.org",
                        "title": "Example",
                    }
                ]
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "output": [{"type": "message", "content": [part]}],
                    "usage": {"input_tokens": 10, "output_tokens": 10},
                },
            )

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="test-key", transport=httpx.MockTransport(handler), **kwargs
            )

        with TemporaryDirectory() as directory:
            settings = Settings(
                environment="testing",
                data_dir=Path(directory),
                cloud_enabled=True,
                web_search_enabled=True,
            )
            with (
                TestClient(create_app(settings)) as client,
                patch.object(cloud_chat, "OpenAIResponsesModel", side_effect=factory),
            ):
                general = client.post(
                    "/api/v1/chat",
                    json={"mode": "smart", "question": "Explain neural networks"},
                )
                self.assertEqual(general.status_code, 200, general.text)
                self.assertEqual(general.json()["routing"]["mode"], "general")
                self.assertFalse(calls[-1].get("tools"))
                web = client.post(
                    "/api/v1/chat/stream",
                    json={"mode": "smart", "question": "Find the latest AI news"},
                )
                self.assertEqual(web.status_code, 200, web.text)
                self.assertIn("event: result", web.text)
                self.assertIn('"web_intent"', web.text)
                self.assertTrue(calls[-1].get("tools"))
                self.assertEqual(len(calls), 2)

    def test_authenticated_smart_request_quota(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "Hello."}],
                        }
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 10},
                },
            )

        def factory(**kwargs):
            return OpenAIResponsesModel(
                api_key="test-key", transport=httpx.MockTransport(handler), **kwargs
            )

        origin = "https://nexus.example"
        auth = ("nexus", "A" * 43)
        with TemporaryDirectory() as directory:
            settings = Settings(
                environment="production",
                data_dir=Path(directory),
                deployment_origin=origin,
                deployment_token=SecretStr(auth[1]),
                private_accounts_enabled=True,
                tenant_workspaces_enabled=True,
                usage_limits_enabled=True,
                cloud_enabled=True,
                web_search_enabled=True,
                usage_requests_per_day=1,
                usage_input_reservation_tokens=1024,
                usage_input_rate_microusd=1_000_000,
                usage_output_rate_microusd=2_000_000,
                usage_web_rate_microusd=10_000,
            )
            with (
                TestClient(create_app(settings), base_url=origin) as client,
                patch.object(cloud_chat, "OpenAIResponsesModel", side_effect=factory),
            ):
                client.auth = auth
                headers = {"Origin": origin}
                credentials = {
                    "email": "smart@example.test",
                    "password": "private testing password",
                }
                self.assertEqual(
                    client.post(
                        "/api/v1/accounts/register", json=credentials, headers=headers
                    ).status_code,
                    201,
                )
                login = client.post(
                    "/api/v1/accounts/login", json=credentials, headers=headers
                )
                self.assertEqual(login.status_code, 200, login.text)
                client.headers["X-NexusAI-Workspace"] = login.json()["id"]
                payload = {"mode": "smart", "question": "Explain neural networks"}
                result = client.post("/api/v1/chat", json=payload, headers=headers)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["routing"]["mode"], "general")
                denied = client.post("/api/v1/chat", json=payload, headers=headers)
                self.assertEqual(denied.status_code, 429)
                usage = client.get("/api/v1/usage").json()
                self.assertEqual(usage["daily"]["requests"], 1)
                self.assertEqual(usage["daily"]["cloud_calls"], 1)
                self.assertEqual(len(calls), 1)
