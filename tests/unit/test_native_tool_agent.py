"""Native protocol and read-only dispatch, independent of a live provider."""

import json
import unittest

import httpx

from nexusai.application.services.tool_agent import run_native_agent
from nexusai.core.exceptions import ModelUnavailableError
from nexusai.domain.interfaces.tool_model import provider_tools, tool_catalog
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def function(name="calculate", arguments='{"expression":"2+3"}', identifier="call_1"):
    return {
        "type": "function_call",
        "id": "fc_" + identifier,
        "call_id": identifier,
        "name": name,
        "arguments": arguments,
        "status": "completed",
    }


def message(text="The result is 5."):
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


class NativeToolTests(unittest.TestCase):
    def model(self, outputs):
        self.requests = []
        sequence = iter(outputs)

        def handler(request):
            self.requests.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                    "output": next(sequence),
                },
            )

        return OpenAIResponsesModel(
            api_key="test", transport=httpx.MockTransport(handler)
        )

    def test_discovery_has_fresh_read_only_schemas(self):
        schemas = provider_tools()
        self.assertEqual(
            {tool["name"] for tool in schemas}, {"calculate", "describe_numbers"}
        )
        schemas[0]["parameters"]["additionalProperties"] = True
        self.assertFalse(provider_tools()[0]["parameters"]["additionalProperties"])
        for tool in tool_catalog():
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])

    def test_multistep_replays_only_current_turn_items(self):
        reasoning = {
            "type": "reasoning",
            "id": "rs_1",
            "summary": [],
            "encrypted_content": "opaque_test_value",
        }
        first = function("describe_numbers", '{"values":[10,20,30,40]}')
        second = function("calculate", '{"expression":"25*1.2"}', "call_2")
        model = self.model([[reasoning, first], [second], [message("30")]])
        result = run_native_agent(model, "Compute mean and increase by 20%.")
        self.assertEqual(result.generation.text, "30")
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(result.generation.input_tokens, 30)
        self.assertEqual(result.generation.output_tokens, 60)
        self.assertEqual(json.loads(result.steps[0].result)["mean"], 25)
        self.assertEqual(json.loads(result.steps[1].result)["value"], 30)
        self.assertNotIn("opaque_test_value", repr(result))
        second_input = self.requests[1]["input"]
        self.assertEqual(second_input[1:3], [reasoning, first])
        self.assertEqual(second_input[3]["call_id"], "call_1")
        self.assertEqual(json.loads(second_input[3]["output"])["result"]["mean"], 25)
        self.assertEqual(self.requests[2]["input"][:4], second_input)
        self.assertEqual(self.requests[2]["input"][4], second)
        for request in self.requests:
            self.assertEqual(request["tools"], provider_tools())
            self.assertFalse(request["parallel_tool_calls"])
            self.assertFalse(request["store"])
            self.assertIn("reasoning.encrypted_content", request["include"])
            self.assertNotIn("previous_response_id", request)

    def test_failed_argument_and_recovery(self):
        model = self.model(
            [
                [function(arguments='{"expression":"1/0"}')],
                [function(identifier="call_2")],
                [message()],
            ]
        )
        result = run_native_agent(model, "Compute.")
        self.assertEqual([s.status for s in result.steps], ["rejected", "completed"])
        self.assertEqual(
            json.loads(self.requests[1]["input"][-1]["output"])["status"], "rejected"
        )

    def test_final_without_function(self):
        result = run_native_agent(self.model([[message()]]), "Hello.")
        self.assertEqual(result.steps, ())
        self.assertEqual(result.model_calls, 1)

    def test_budget(self):
        calls = [[function(identifier=f"call_{index}")] for index in range(3)]
        result = run_native_agent(self.model([*calls, [message()]]), "Compute.")
        self.assertEqual(result.model_calls, 4)
        self.assertEqual(len(result.steps), 3)
        self.assertEqual(self.requests[-1]["tool_choice"], "none")
        with self.assertRaises(ModelUnavailableError):
            run_native_agent(
                self.model([*calls, [function(identifier="call_9")]]), "Compute."
            )
        self.assertEqual(len(self.requests), 4)

    def test_duplicate_id(self):
        with self.assertRaises(ModelUnavailableError):
            run_native_agent(self.model([[function()], [function()]]), "Compute.")
        self.assertEqual(len(self.requests), 2)

    def test_rejects_unknown_parallel_malformed_and_oversized_protocol(self):
        cases = [
            [function(name="shell")],
            [function(), function(identifier="call_2")],
            [function(arguments='{"expression":"1+1","expression":"2+2"}')],
            [function(arguments='{"expression":1e999}')],
            [function(arguments="[]")],
            [function(identifier="")],
            [function(arguments="x" * 12001)],
            [{"type": "web_search_call"}],
            [{"type": "mcp_call"}],
            [{"type": "reasoning", "encrypted_content": "x" * 128001}, function()],
            [message("")],
            [{"type": "message", "role": "user", "content": []}],
        ]
        for output in cases:
            with (
                self.subTest(output=str(output)[:80]),
                self.assertRaises(ModelUnavailableError),
            ):
                run_native_agent(self.model([output]), "Compute.")
            self.assertEqual(len(self.requests), 1)
