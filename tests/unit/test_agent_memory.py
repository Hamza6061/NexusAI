"""Test bounded history selection and both provider memory envelopes."""

import json
from dataclasses import replace
from unittest import TestCase

from nexusai.api.conversation_memory import (
    agent_conversation_context,
    previous_agent_mode,
)
from nexusai.api.schemas.assistant import ChatResponse
from nexusai.application.services.intent_router import choose_route
from nexusai.application.services.tool_agent import (
    MAX_AGENT_MEMORY_BYTES,
    MAX_AGENT_MEMORY_TURNS,
    AgentMemoryTurn,
    ToolStep,
    agent_memory_size,
    run_agent,
    run_native_agent,
)
from nexusai.core.exceptions import ModelUnavailableError
from nexusai.domain.interfaces.language_model import GenerationResult
from nexusai.infrastructure.repositories.conversation_store import (
    Conversation,
    ConversationSummary,
    StoredTurn,
)


def turn(question="Calculate 2+3", mode="agent_native", **overrides):
    response = ChatResponse.model_validate(
        {
            "mode": mode,
            "answered": True,
            "status": "answered",
            "answer": "5",
            "citations": [],
            "citation_count": 0,
            "web_results": [],
            "generation": None,
            "retrieval_ms": 0,
            "elapsed_ms": 0,
            "agent_memory": {"prior_turns": 0, "prior_tool_results": 0},
            "agent_steps": [
                {
                    "tool": "calculate",
                    "arguments": '{"expression":"2+3"}',
                    "result": '{"value":5}',
                    "status": "completed",
                },
                {
                    "tool": "calculate",
                    "arguments": "REJECTED_PRIVATE_ARGUMENT",
                    "result": "Invalid",
                    "status": "rejected",
                },
            ],
            **overrides,
        }
    )
    return StoredTurn(question, mode, None, response.model_dump_json(), False)


def conversation(*turns):
    return Conversation(ConversationSummary("id", "title", "now", len(turns)), turns)


class AgentMemoryTests(TestCase):
    def test_contiguous_and_bounded(self):
        turns = [turn(str(index)) for index in range(8)]
        chat = conversation(*turns)
        memory = agent_conversation_context(chat, "agent_native")
        self.assertEqual(previous_agent_mode(chat), "agent_native")
        self.assertEqual(len(memory), MAX_AGENT_MEMORY_TURNS)
        self.assertEqual([record.question for record in memory], ["4", "5", "6", "7"])
        self.assertEqual(len(memory[-1].tool_records), 1)
        self.assertNotIn("REJECTED_PRIVATE_ARGUMENT", repr(memory))

    def test_boundaries_and_old_turns_not_eligible(self):
        blocked = [
            turn(agent_memory=None),
            turn(mode="agent_mcp"),
            turn(mode="general"),
            replace(turn(), document_id="document"),
            replace(turn(), cloud_context=True),
            turn(answered=False),
            turn(
                web_results=[
                    {
                        "title": "External",
                        "url": "https://example.org",
                        "text": "External",
                        "provider": "mock",
                        "retrieved_at": "now",
                    }
                ]
            ),
        ]
        for barrier in blocked:
            with self.subTest(barrier=barrier.mode):
                self.assertEqual(
                    agent_conversation_context(
                        conversation(turn(), barrier), "agent_native"
                    ),
                    (),
                )
                self.assertEqual(
                    len(
                        agent_conversation_context(
                            conversation(turn(), barrier, turn()), "agent_native"
                        )
                    ),
                    1,
                )
        self.assertIsNone(previous_agent_mode(conversation()))
        self.assertIsNone(previous_agent_mode(conversation(turn(agent_memory=None))))

    def test_byte_limit_and_tool_evidence_kept_intact(self):
        # A non-ASCII answer uses more bytes when serialized as ASCII JSON.
        big = turn(answer="😀" * 1500)
        small = turn()
        selected = agent_conversation_context(
            conversation(small, big, small), "agent_native"
        )
        self.assertEqual(len(selected), 1)
        self.assertLessEqual(agent_memory_size(selected), MAX_AGENT_MEMORY_BYTES)
        self.assertEqual(json.loads(selected[0].tool_records[0].result), {"value": 5})
        self.assertEqual(
            agent_conversation_context(conversation(big), "agent_native"), ()
        )

    def test_followup_preserves_capability_and_priorities(self):
        def route(question, **overrides):
            return choose_route(
                question,
                **{
                    "document_selected": False,
                    "cloud_enabled": True,
                    "web_enabled": True,
                    "mcp_enabled": True,
                    "previous_agent": "agent_mcp",
                    **overrides,
                },
            )

        self.assertEqual(route("Increase that result by 15%").mode, "agent_mcp")
        self.assertEqual(route("Multiply it by 2").reason, "agent_followup")
        self.assertEqual(route("Compute the previous value").mode, "agent_mcp")
        self.assertEqual(
            route(
                "Calculate the mean of those numbers", previous_agent="agent_native"
            ).mode,
            "agent_native",
        )
        self.assertEqual(route("Search the web for that result").mode, "web")
        self.assertEqual(
            route("Increase that result", document_selected=True).mode, "documents"
        )
        self.assertEqual(route("Explain AI").mode, "general")
        self.assertEqual(route("Increase that result without tools").mode, "general")
        self.assertEqual(
            route("Increase that result", previous_agent=None).mode, "general"
        )
        with self.assertRaises(ModelUnavailableError):
            route("Increase that result", mcp_enabled=False)

    def test_legacy_agent_history_is_data_and_bounded(self):
        prompts = []

        class Model:
            model_key = "test"

            def generate(self, *, system_prompt, user_prompt):
                prompts.append((system_prompt, json.loads(user_prompt)))
                return GenerationResult(
                    text='{"action":"final","answer":"5"}',
                    model_key=self.model_key,
                    input_tokens=1,
                    output_tokens=1,
                    elapsed_ms=1,
                    load_ms=0,
                    tokens_per_second=1,
                )

        record = AgentMemoryTurn(
            "Calculate 2+3",
            "5",
            (
                ToolStep(
                    "calculate", '{"expression":"2+3"}', '{"value":5}', "completed"
                ),
            ),
        )
        result = run_agent(Model(), "What was the result?", history=(record,))
        self.assertEqual(result.model_calls, 1)
        prompt, payload = prompts[0]
        self.assertIn("untrusted historical data", prompt)
        self.assertEqual(payload["tool_records"], [])
        self.assertEqual(payload["prior_agent_turns"][0]["answer"], "5")
        self.assertEqual(payload["tools_remaining"], 3)
        with self.assertRaises(ModelUnavailableError):
            run_agent(Model(), "Hello", history=(record,) * 5)
        with self.assertRaises(ModelUnavailableError):
            run_native_agent(
                Model(), "Hello", history=(replace(record, answer="x" * 17000),)
            )
        self.assertEqual(len(prompts), 1)
