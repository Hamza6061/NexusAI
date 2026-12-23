"""Bounded action protocol and deterministic local computation."""

import json
import unittest

from nexusai.application.services.tool_agent import (
    MAX_TOOL_STEPS,
    ToolInputError,
    calculate,
    describe_numbers,
    run_agent,
)
from nexusai.core.exceptions import ModelUnavailableError
from nexusai.domain.interfaces.language_model import GenerationResult


class SimulatedModel:
    model_key = "test-agent"

    def __init__(self, actions, returned_model=None):
        self.actions = iter(actions)
        self.prompts = []
        self.returned_model = returned_model or self.model_key

    def generate(self, *, system_prompt, user_prompt):
        self.prompts.append(json.loads(user_prompt))
        action = next(self.actions)
        return GenerationResult(
            text=action if isinstance(action, str) else json.dumps(action),
            model_key=self.returned_model,
            input_tokens=12,
            output_tokens=18,
            elapsed_ms=1.0,
            load_ms=0.0,
            tokens_per_second=18000,
        )


def tool(expression):
    return {
        "action": "tool",
        "tool": "calculate",
        "arguments": {"expression": expression},
    }


FINAL = {"action": "final", "answer": "The calculation is complete."}


class ToolAgentTests(unittest.TestCase):
    def test_calculator(self):
        for expression, expected in [
            ("(12 + 8) * 3 / 2", 30),
            ("-2**2 + +6", 2),
            ("2**10 % 7", 2),
            ("sqrt(81) + abs(-2)", 11),
            ("log(exp(2)) + log10(100)", 4),
            ("sin(0) + cos(0)", 1),
            ("1.5e2 / 3", 50),
        ]:
            with self.subTest(expression=expression):
                self.assertAlmostEqual(calculate(expression), expected)

    def test_rejects_non_arithmetic_and_resource_abuse(self):
        for expression in [
            "__import__('os').getcwd()",
            "open('/tmp/x', 'w')",
            "(1).__class__",
            "lambda: 3",
            "[1, 2][0]",
            "[1 for i in range(10)]",
            "sqrt(x=9)",
            "sqrt(1, 2)",
            "True",
            "1j",
            "1//2",
            "1/0",
            "sqrt(-1)",
            "exp(1000)",
            "1e101",
            "1e999",
            "2**100",
            "1e100 * 2",
            "1+" * 27 + "1",
            "1" * 241,
            "",
            None,
            "1 +",
        ]:
            with self.subTest(expression=expression), self.assertRaises(ToolInputError):
                calculate(expression)

    def test_statistics(self):
        summary = describe_numbers([2, 4, 6, 8])
        self.assertEqual(summary["count"], 4)
        self.assertEqual(summary["sum"], 20)
        self.assertEqual(summary["mean"], 5)
        self.assertEqual(summary["median"], 5)
        self.assertEqual(summary["min"], 2)
        self.assertEqual(summary["max"], 8)
        self.assertEqual(summary["population_variance"], 5)
        self.assertAlmostEqual(summary["population_standard_deviation"], 5**0.5)
        self.assertEqual(describe_numbers([7])["population_variance"], 0)

    def test_statistics_input_limits(self):
        for values in ([], "1,2", [True], [1] * 101, [float("inf")], [10**500]):
            with self.subTest(values=values), self.assertRaises(ToolInputError):
                describe_numbers(values)

    def test_multistep_agent(self):
        model = SimulatedModel(
            [
                {
                    "action": "tool",
                    "tool": "describe_numbers",
                    "arguments": {"values": [10, 20, 30, 40]},
                },
                tool("25 * 1.2"),
                FINAL,
            ]
        )
        result = run_agent(model, "Find the mean and increase it by 20%.")
        self.assertEqual(result.model_calls, 3)
        self.assertEqual(result.generation.input_tokens, 36)
        self.assertEqual(result.generation.output_tokens, 54)
        self.assertEqual(result.steps[0].status, "completed")
        self.assertEqual(json.loads(result.steps[0].result)["mean"], 25)
        self.assertEqual(json.loads(result.steps[1].result)["value"], 30)
        self.assertEqual(len(model.prompts[0]["tool_records"]), 0)
        self.assertEqual(len(model.prompts[2]["tool_records"]), 2)
        self.assertEqual(model.prompts[2]["tools_remaining"], 1)

    def test_rejected_actions_can_recover_within_budget(self):
        model = SimulatedModel([tool("1/0"), tool("2+3"), FINAL])
        result = run_agent(model, "Calculate.")
        self.assertEqual(
            [step.status for step in result.steps], ["rejected", "completed"]
        )
        self.assertEqual(json.loads(result.steps[1].result)["value"], 5)

    def test_final_without_tool(self):
        result = run_agent(SimulatedModel([FINAL]), "Hello.")
        self.assertEqual(result.steps, ())
        self.assertEqual(result.model_calls, 1)

    def test_tool_budget_is_enforced(self):
        model = SimulatedModel([tool("1+1")] * (MAX_TOOL_STEPS + 1))
        with self.assertRaises(ModelUnavailableError):
            run_agent(model, "Keep calculating forever.")
        self.assertEqual(len(model.prompts), MAX_TOOL_STEPS + 1)
        self.assertEqual(model.prompts[-1]["tools_remaining"], 0)

        model = SimulatedModel([tool("1+1")] * MAX_TOOL_STEPS + [FINAL])
        result = run_agent(model, "Three steps.")
        self.assertEqual(len(result.steps), MAX_TOOL_STEPS)
        self.assertEqual(result.model_calls, MAX_TOOL_STEPS + 1)

    def test_protocol_rejects_unapproved_or_malformed_actions(self):
        actions = [
            '{"action":"tool","action":"final","answer":"duplicate"}',
            '{"action":"tool","tool":"calculate","arguments":{"expression":1e999}}',
            '{"action":"tool","tool":"calculate","arguments":{"expression":NaN}}',
            r'{"action":"final","answer":"\ud800"}',
            "not JSON",
            "[]",
            "x" * 12001,
            {"action": "final", "answer": ""},
            {"action": "final", "answer": "ok", "extra": "bad"},
            {"action": "tool", "tool": "shell", "arguments": {}},
            {"action": "tool", "tool": "calculate", "arguments": "wrong"},
            {"action": "tool", "tool": ["calculate"], "arguments": {}},
        ]
        for action in actions:
            with self.subTest(action=action), self.assertRaises(ModelUnavailableError):
                run_agent(SimulatedModel([action]), "Try this.")

    def test_bad_tool_arguments_do_not_execute(self):
        for name, args in [
            ("calculate", {"expression": "1+2", "extra": 1}),
            ("describe_numbers", {"extra": [1, 2]}),
            ("describe_numbers", {"values": [True]}),
            ("calculate", {"expression": "x" * 4100}),
        ]:
            model = SimulatedModel(
                [{"action": "tool", "tool": name, "arguments": args}, FINAL]
            )
            result = run_agent(model, "Test rejected input.")
            self.assertEqual(result.steps[0].status, "rejected")

    def test_mismatched_provider_model(self):
        with self.assertRaises(ModelUnavailableError):
            run_agent(SimulatedModel([FINAL], returned_model="other"), "Hello.")
