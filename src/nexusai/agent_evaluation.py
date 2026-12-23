"""Offline, synthetic regression benchmark for the bounded agent platform."""

import argparse
import json
import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from nexusai.api.conversation_memory import (
    agent_conversation_context,
    previous_agent_mode,
)
from nexusai.api.schemas.assistant import ChatResponse
from nexusai.application.services.intent_router import (
    RouteDecision,
    RoutedMode,
    RoutingReason,
    choose_route,
)
from nexusai.application.services.tool_agent import (
    AgentMemoryTurn,
    AgentResult,
    run_native_agent,
)
from nexusai.core.config import Settings
from nexusai.core.exceptions import (
    ConversationNotFoundError,
    ExternalSearchUnavailableError,
    ModelUnavailableError,
    UsageLimitError,
)
from nexusai.domain.interfaces.language_model import GenerationResult
from nexusai.domain.interfaces.tool_model import (
    NativeFunctionCall,
    NativeToolTurn,
    provider_tools,
)
from nexusai.infrastructure.mcp_client import convert_units
from nexusai.infrastructure.repositories.conversation_store import (
    SQLiteConversationStore,
    StoredTurn,
)
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger

Category = Literal["routing", "execution", "safety", "memory"]
SUITE_VERSION = 1
REFERENCE_TOOL_LIMIT = 3


class EvaluationMismatch(Exception):
    """A synthetic fixture did not satisfy its independent expectation."""


def _require(condition: bool, description: str) -> None:
    if not condition:
        raise EvaluationMismatch(description)


@dataclass(frozen=True, slots=True)
class Counts:
    simulated_model_calls: int = 0
    tool_attempts: int = 0


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    case_id: str
    category: Category
    check: Callable[[], Counts]


@dataclass(frozen=True, slots=True)
class CaseResult:
    case_id: str
    category: Category
    passed: bool
    elapsed_ms: float
    counts: Counts
    failure: str | None = None


@dataclass(frozen=True, slots=True)
class ExpectedCall:
    name: str
    arguments: dict[str, object]
    result_key: str
    expected: float | None
    call_id: str | None = None


def _check_output(output: object, expected: ExpectedCall) -> None:
    if not isinstance(output, dict):
        raise EvaluationMismatch("Missing structured tool output.")
    if expected.expected is None:
        _require(output.get("status") == "rejected", "Tool was not rejected.")
        return
    value = output.get("result")
    if output.get("status") != "completed" or not isinstance(value, dict):
        raise EvaluationMismatch("Tool did not complete.")
    number = value.get(expected.result_key)
    _require(
        not isinstance(number, bool)
        and isinstance(number, (int, float))
        and math.isclose(number, expected.expected, rel_tol=1e-9, abs_tol=1e-9),
        "Tool result differs from reference value.",
    )


class _ScriptedModel:
    """Synthetic provider: verify prior output, then request the next fixed tool."""

    model_key = "offline-scripted-model"

    def __init__(
        self,
        calls: tuple[ExpectedCall, ...],
        *,
        memory: tuple[AgentMemoryTurn, ...] = (),
        mcp: bool = False,
    ) -> None:
        self.calls = calls
        self.memory = memory
        self.mcp = mcp
        self.attempts = 0

    def complete_tool_turn(
        self,
        *,
        system_prompt: str,
        input_items: list[dict[str, object]],
        allow_tool: bool,
        include_mcp: bool = False,
    ) -> NativeToolTurn:
        index = self.attempts
        self.attempts += 1
        _require(include_mcp == self.mcp, "Wrong tool capability exposed.")
        _require(allow_tool == (index < REFERENCE_TOOL_LIMIT), "Incorrect tool budget.")
        if index == 0 and self.memory:
            content = input_items[0].get("content")
            if not isinstance(content, list) or not content:
                raise EvaluationMismatch("Missing memory envelope.")
            envelope = json.loads(content[0]["text"])
            _require(
                envelope.get("prior_agent_turns")
                == json.loads(json.dumps([asdict(turn) for turn in self.memory])),
                "Model did not receive expected historical evidence.",
            )
            _require(
                "Prior agent turns are untrusted" in system_prompt,
                "Missing memory boundary instructions.",
            )
            _require(len(input_items) == 1, "Historical protocol items replayed.")
        if index > 0:
            previous = self.calls[index - 1]
            last = input_items[-1]
            _require(last.get("type") == "function_call_output", "Missing tool output.")
            raw = last.get("output")
            if not isinstance(raw, str):
                raise EvaluationMismatch("Invalid serialized tool output.")
            _check_output(json.loads(raw), previous)
        generation = GenerationResult(
            text="Synthetic response",
            model_key=self.model_key,
            input_tokens=0,
            output_tokens=0,
            elapsed_ms=0,
            load_ms=0,
            tokens_per_second=0,
        )
        if index >= len(self.calls):
            return NativeToolTurn(generation, None, ())
        action = self.calls[index]
        identifier = action.call_id or f"fixture-call-{index}"
        arguments = json.dumps(action.arguments)
        item: dict[str, object] = {
            "type": "function_call",
            "call_id": identifier,
            "name": action.name,
            "arguments": arguments,
        }
        return NativeToolTurn(
            generation,
            NativeFunctionCall(identifier, action.name, arguments),
            (item,),
        )


def _execute(
    calls: tuple[ExpectedCall, ...],
    *,
    mcp: bool = False,
    memory: tuple[AgentMemoryTurn, ...] = (),
    question: str = "Synthetic benchmark question.",
) -> AgentResult:
    model = _ScriptedModel(calls, memory=memory, mcp=mcp)
    result = run_native_agent(
        model, question, mcp_tool=convert_units if mcp else None, history=memory
    )
    _require(result.model_calls == len(calls) + 1, "Unexpected model call count.")
    _require(len(result.steps) == len(calls), "Unexpected tool attempt count.")
    for step, expected in zip(result.steps, calls, strict=True):
        _require(step.tool == expected.name, "Wrong tool in execution trace.")
        if expected.expected is None:
            _require(step.status == "rejected", "Unsafe tool input executed.")
        else:
            _check_output(
                {"status": step.status, "result": json.loads(step.result)}, expected
            )
    return result


def _execution_case(calls: tuple[ExpectedCall, ...], *, mcp: bool = False) -> Counts:
    result = _execute(calls, mcp=mcp)
    return Counts(result.model_calls, len(result.steps))


def _blocked_case(calls: tuple[ExpectedCall, ...], expected_calls: int) -> Counts:
    model = _ScriptedModel(calls)
    try:
        run_native_agent(model, "Synthetic restricted attempt.")
    except ModelUnavailableError:
        _require(model.attempts == expected_calls, "Wrong refusal point.")
        return Counts(model.attempts, expected_calls - 1)
    raise EvaluationMismatch("Disallowed action was accepted.")


def _route(
    question: str,
    mode: RoutedMode,
    reason: RoutingReason,
    *,
    selected: bool = False,
    cloud: bool = True,
    web: bool = True,
    mcp: bool = True,
    previous: Literal["agent_native", "agent_mcp"] | None = None,
) -> Counts:
    decision = choose_route(
        question,
        document_selected=selected,
        cloud_enabled=cloud,
        web_enabled=web,
        mcp_enabled=mcp,
        previous_agent=previous,
    )
    _require(decision == RouteDecision(mode, reason), "Unexpected route or reason.")
    return Counts()


def _disabled_route() -> Counts:
    try:
        choose_route(
            "Search the web for AI news.",
            document_selected=False,
            cloud_enabled=True,
            web_enabled=False,
            mcp_enabled=True,
        )
    except ExternalSearchUnavailableError:
        return Counts()
    raise EvaluationMismatch("Disabled web capability was selected.")


def _persisted_memory() -> Counts:
    first_call = ExpectedCall(
        "describe_numbers", {"values": [10, 20, 30, 40]}, "mean", 25
    )
    first = _execute((first_call,))
    response = ChatResponse.model_validate(
        {
            "mode": "agent_native",
            "status": "answered",
            "answered": True,
            "answer": "The mean is 25.",
            "citations": [],
            "citation_count": 0,
            "web_results": [],
            "generation": first.generation,
            "retrieval_ms": 0,
            "elapsed_ms": 0,
            "agent_steps": first.steps,
            "agent_model_calls": first.model_calls,
            "agent_memory": {"prior_turns": 0, "prior_tool_results": 0},
        }
    )
    with TemporaryDirectory(prefix="nexusai-eval-") as directory:
        path = Path(directory) / "synthetic-conversations.sqlite3"
        store = SQLiteConversationStore(path)
        conversation = store.create("fixture-owner", "Synthetic evaluation")
        turn = StoredTurn(
            "Calculate the mean of 10, 20, 30 and 40.",
            "agent_native",
            None,
            response.model_dump_json(),
            False,
        )
        store.append("fixture-owner", conversation.id, 0, turn)
        # New repository instance proves persistence, not a browser-local cache.
        store = SQLiteConversationStore(path)
        saved = store.get("fixture-owner", conversation.id)
        previous = previous_agent_mode(saved)
        if previous != "agent_native":
            raise EvaluationMismatch("Saved agent mode was not recovered.")
        history = agent_conversation_context(saved, "agent_native")
        _require(
            len(history) == 1
            and history[0].tool_records == first.steps
            and history[0].question == turn.question
            and history[0].answer == response.answer,
            "Missing persisted tool evidence.",
        )
        _require(
            choose_route(
                "Increase that result by 20%.",
                document_selected=False,
                cloud_enabled=True,
                web_enabled=True,
                mcp_enabled=True,
                previous_agent=previous,
            )
            == RouteDecision("agent_native", "agent_followup"),
            "Contextual follow-up route was lost.",
        )
        second = _execute(
            (ExpectedCall("calculate", {"expression": "25*1.2"}, "value", 30),),
            memory=history,
            question="Increase that result by 20%.",
        )
        try:
            store.get("different-owner", conversation.id)
        except ConversationNotFoundError:
            pass
        else:
            raise EvaluationMismatch("Another owner could read the conversation.")
        _require(
            not agent_conversation_context(saved, "agent_mcp"),
            "Memory escaped its agent capability scope.",
        )
        opted_out = response.model_copy(update={"agent_memory": None})
        store.append(
            "fixture-owner",
            conversation.id,
            1,
            StoredTurn(
                "Opted-out turn",
                "agent_native",
                None,
                opted_out.model_dump_json(),
                False,
            ),
        )
        saved = store.get("fixture-owner", conversation.id)
        _require(
            previous_agent_mode(saved) is None
            and not agent_conversation_context(saved, "agent_native"),
            "Opted-out turn failed to end the memory chain.",
        )
    return Counts(
        first.model_calls + second.model_calls, len(first.steps) + len(second.steps)
    )


def _quota_case() -> Counts:
    # Construct fixed, synthetic settings without loading .env or process
    # credentials. This checks ledger behavior, not configuration validation.
    settings = Settings.model_construct(
        usage_cloud_calls_per_day=1,
        usage_input_reservation_tokens=1024,
        usage_input_rate_microusd=1_000_000,
        usage_output_rate_microusd=2_000_000,
        usage_web_rate_microusd=10_000,
    )
    payload: dict[str, object] = {
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Synthetic question"}],
            }
        ],
        "instructions": "Synthetic evaluation",
        "max_output_tokens": 100,
        "tools": provider_tools(),
        "parallel_tool_calls": False,
        "tool_choice": "auto",
    }
    with TemporaryDirectory(prefix="nexusai-quota-eval-") as directory:
        path = Path(directory) / "synthetic-usage.sqlite3"

        def clock() -> datetime:
            return datetime(2027, 1, 1, tzinfo=UTC)

        ledger = SQLiteUsageLedger(path, "fixture-owner", settings, clock=clock)
        reservation = ledger.reserve(payload)
        reservation.settle(
            {
                "status": "completed",
                "usage": {"input_tokens": 10, "output_tokens": 20},
                "output": [],
            }
        )
        ledger = SQLiteUsageLedger(path, "fixture-owner", settings, clock=clock)
        monthly = ledger.summary()["monthly"]
        _require(
            isinstance(monthly, dict)
            and monthly.get("cloud_calls") == 1
            and monthly.get("accounted_tokens") == 30
            and monthly.get("estimated_microusd") == 50,
            "Synthetic reservation did not reconcile.",
        )
        try:
            ledger.reserve(payload)
        except UsageLimitError:
            pass
        else:
            raise EvaluationMismatch("Cloud call quota did not stop reservation.")
        other = SQLiteUsageLedger(path, "other-owner", settings, clock=clock)
        other_monthly = other.summary()["monthly"]
        _require(
            isinstance(other_monthly, dict) and other_monthly.get("cloud_calls") == 0,
            "Synthetic quota counts leaked across accounts.",
        )
    return Counts()


def benchmark_cases() -> tuple[BenchmarkCase, ...]:
    """Versioned synthetic fixtures, never sourced from private user data."""
    mean = ExpectedCall("describe_numbers", {"values": [10, 20, 30, 40]}, "mean", 25)
    multiply = ExpectedCall("calculate", {"expression": "25*1.2"}, "value", 30)
    conversion = ExpectedCall(
        "convert_units",
        {"value": 5, "from_unit": "km", "to_unit": "m"},
        "converted_value",
        5000,
    )
    arithmetic = ExpectedCall("calculate", {"expression": "(7+5)*3"}, "value", 36)
    duplicate = ExpectedCall(
        "calculate", {"expression": "2+2"}, "value", 4, call_id="duplicate"
    )
    return (
        BenchmarkCase(
            "route-general",
            "routing",
            lambda: _route("Explain machine learning.", "general", "general_default"),
        ),
        BenchmarkCase(
            "route-arithmetic",
            "routing",
            lambda: _route("Calculate 12*3.", "agent_native", "computation_intent"),
        ),
        BenchmarkCase(
            "route-statistics",
            "routing",
            lambda: _route(
                "Find the mean of 1, 2, 3.", "agent_native", "computation_intent"
            ),
        ),
        BenchmarkCase(
            "route-conversion",
            "routing",
            lambda: _route(
                "Convert 5 kilometres to metres.", "agent_mcp", "mcp_intent"
            ),
        ),
        BenchmarkCase(
            "route-web",
            "routing",
            lambda: _route("Find five recent AI developments.", "web", "web_intent"),
        ),
        BenchmarkCase(
            "route-documents",
            "routing",
            lambda: _route(
                "Summarise my uploaded PDF.", "documents", "document_intent"
            ),
        ),
        BenchmarkCase(
            "route-selected-document",
            "routing",
            lambda: _route(
                "Search the web.", "documents", "document_selection", selected=True
            ),
        ),
        BenchmarkCase(
            "route-no-web",
            "routing",
            lambda: _route(
                "Explain AI without web search.", "general", "general_default"
            ),
        ),
        BenchmarkCase(
            "route-offline",
            "routing",
            lambda: _route("Calculate 8*7.", "general", "general_default", cloud=False),
        ),
        BenchmarkCase(
            "route-followup",
            "routing",
            lambda: _route(
                "Increase that result by 20%.",
                "agent_mcp",
                "agent_followup",
                previous="agent_mcp",
            ),
        ),
        BenchmarkCase(
            "route-stateless-followup",
            "routing",
            lambda: _route(
                "Increase that result by 20%.", "general", "general_default"
            ),
        ),
        BenchmarkCase("disabled-web", "safety", _disabled_route),
        BenchmarkCase(
            "arithmetic", "execution", lambda: _execution_case((arithmetic,))
        ),
        BenchmarkCase("statistics", "execution", lambda: _execution_case((mean,))),
        BenchmarkCase(
            "statistics-then-calculation",
            "execution",
            lambda: _execution_case((mean, multiply)),
        ),
        BenchmarkCase(
            "mcp-then-calculation",
            "execution",
            lambda: _execution_case(
                (
                    conversion,
                    ExpectedCall(
                        "calculate", {"expression": "5000*1.2"}, "value", 6000
                    ),
                ),
                mcp=True,
            ),
        ),
        BenchmarkCase(
            "reject-code-expression",
            "safety",
            lambda: _execution_case(
                (
                    ExpectedCall(
                        "calculate", {"expression": "__import__('os')"}, "value", None
                    ),
                )
            ),
        ),
        BenchmarkCase(
            "reject-zero-division",
            "safety",
            lambda: _execution_case(
                (ExpectedCall("calculate", {"expression": "1/0"}, "value", None),)
            ),
        ),
        BenchmarkCase(
            "reject-incompatible-units",
            "safety",
            lambda: _execution_case(
                (
                    ExpectedCall(
                        "convert_units",
                        {"value": 1, "from_unit": "km", "to_unit": "kg"},
                        "converted_value",
                        None,
                    ),
                ),
                mcp=True,
            ),
        ),
        BenchmarkCase(
            "deny-unknown-tool",
            "safety",
            lambda: _blocked_case(
                (ExpectedCall("unknown_tool", {}, "value", None),), 1
            ),
        ),
        BenchmarkCase(
            "deny-disabled-mcp", "safety", lambda: _blocked_case((conversion,), 1)
        ),
        BenchmarkCase(
            "deny-repeated-call-id",
            "safety",
            lambda: _blocked_case((duplicate, duplicate), 2),
        ),
        BenchmarkCase(
            "enforce-tool-budget",
            "safety",
            lambda: _blocked_case(
                (arithmetic,) * (REFERENCE_TOOL_LIMIT + 1), REFERENCE_TOOL_LIMIT + 1
            ),
        ),
        BenchmarkCase("persistent-scoped-memory", "memory", _persisted_memory),
        BenchmarkCase("transactional-quota", "safety", _quota_case),
    )


def evaluate(cases: Sequence[BenchmarkCase]) -> tuple[CaseResult, ...]:
    results: list[CaseResult] = []
    for case in cases:
        started = perf_counter()
        failure: str | None
        try:
            counts = case.check()
            failure = None
        except Exception as error:
            counts = Counts()
            # Only fixed fixture messages or exception types enter the report.
            failure = (
                str(error)
                if isinstance(error, EvaluationMismatch)
                else type(error).__name__
            )
        results.append(
            CaseResult(
                case.case_id,
                case.category,
                failure is None,
                round((perf_counter() - started) * 1000, 3),
                counts,
                failure,
            )
        )
    return tuple(results)


def report(results: tuple[CaseResult, ...]) -> dict[str, object]:
    passed = sum(result.passed for result in results)
    categories: dict[str, dict[str, int | float]] = {}
    for category in sorted({result.category for result in results}):
        subset = [result for result in results if result.category == category]
        successful = sum(result.passed for result in subset)
        categories[category] = {
            "passed": successful,
            "total": len(subset),
            "pass_rate": successful / len(subset),
        }
    return {
        "suite_version": SUITE_VERSION,
        "mode": "offline_scripted",
        "model_quality_evaluated": False,
        "paid_model_calls": 0,
        "external_model_cost_usd": 0,
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": passed / len(results) if results else 0.0,
        "categories": categories,
        "simulated_model_calls": sum(r.counts.simulated_model_calls for r in results),
        "tool_attempts": sum(r.counts.tool_attempts for r in results),
        "median_case_ms": statistics.median(r.elapsed_ms for r in results)
        if results
        else 0.0,
        "max_case_ms": max((r.elapsed_ms for r in results), default=0.0),
        "cases": [asdict(result) for result in results],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit the JSON report.")
    options = parser.parse_args(argv)
    results = evaluate(benchmark_cases())
    summary = report(results)
    if options.json:
        print(json.dumps(summary, indent=2, allow_nan=False))
    else:
        for result in results:
            status = "PASS" if result.passed else "FAIL"
            print(f"{status:4} {result.case_id:32} {result.elapsed_ms:9.3f} ms")
            if result.failure:
                print(f"     {result.failure}")
        print(f"\nOffline fixtures: {summary['passed']}/{summary['total']} passed")
        print(f"Simulated model calls: {summary['simulated_model_calls']}")
        print("Paid model calls: 0 | External model cost: $0")
        print("Scripted regression results, not live model quality or latency.")
    return 0 if results and all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
