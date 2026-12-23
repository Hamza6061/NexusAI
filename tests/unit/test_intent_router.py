"""Deterministic routing is local, conservative and capability-aware."""

from unittest import TestCase

from nexusai.application.services.intent_router import RouteDecision, choose_route
from nexusai.core.exceptions import (
    ExternalSearchUnavailableError,
    ModelUnavailableError,
)


class TestIntentRouter(TestCase):
    def route(self, question: str, **overrides: bool) -> RouteDecision:
        flags = {
            "document_selected": False,
            "cloud_enabled": True,
            "web_enabled": True,
            "mcp_enabled": True,
        }
        flags.update(overrides)
        return choose_route(question, **flags)

    def test_supported_intents(self):
        cases = (
            ("Explain machine learning", "general", "general_default"),
            ("What is web search?", "general", "general_default"),
            ("Explain how to calculate the mean", "general", "general_default"),
            ("Explain the second development", "general", "general_default"),
            ("Explain MCP in AI", "general", "general_default"),
            ("Summarise my uploaded PDF", "documents", "document_intent"),
            ("Search the web for AI news", "web", "web_intent"),
            ("Find five recent AI developments", "web", "web_intent"),
            ("Find the latest AI news", "web", "web_intent"),
            ("Calculate the mean of 10, 20, 30", "agent_native", "computation_intent"),
            ("Use your calculator to solve this", "agent_native", "computation_intent"),
            ("Convert 5 km to metres", "agent_mcp", "mcp_intent"),
            ("Use MCP to convert units", "agent_mcp", "mcp_intent"),
            ("Do not search the web for latest AI news", "general", "general_default"),
            ("Calculate 3 + 4 without tools", "general", "general_default"),
            ("Do not use MCP to convert 5 km to m", "general", "general_default"),
        )
        for question, mode, reason in cases:
            with self.subTest(question=question):
                result = self.route(question)
                self.assertEqual((result.mode, result.reason), (mode, reason))

    def test_document_scope_wins(self):
        self.assertEqual(
            self.route("Search the web for AI news", document_selected=True),
            RouteDecision("documents", "document_selection"),
        )
        for question in (
            "Search the web and compare it to my uploaded PDF",
            "Use MCP on my documents",
            "Calculate the mean of 10 and 20 in my notes",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.route(question).mode, "documents")

    def test_unavailable_capabilities(self):
        with self.assertRaises(ExternalSearchUnavailableError):
            self.route("Search the web for news", web_enabled=False)
        with self.assertRaises(ModelUnavailableError):
            self.route("Use MCP to convert 5 km to m", mcp_enabled=False)
        with self.assertRaises(ModelUnavailableError):
            self.route("Use MCP to convert units", cloud_enabled=False)
        with self.assertRaises(ModelUnavailableError):
            self.route("Use a calculator", cloud_enabled=False)  # explicit tool
        self.assertEqual(
            self.route("Calculate 3 + 4", cloud_enabled=False).mode, "general"
        )
        self.assertEqual(
            self.route("Convert 5 km to metres", mcp_enabled=False).mode, "general"
        )
        self.assertEqual(self.route("Search the web", cloud_enabled=False).mode, "web")
        self.assertEqual(
            self.route(
                "Search the web", document_selected=True, web_enabled=False
            ).mode,
            "documents",
        )
