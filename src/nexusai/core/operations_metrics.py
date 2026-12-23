"""Process-local, bounded-cardinality operational counters; no content storage."""

import math
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import Literal

HTTP_GROUPS = (
    "health",
    "chat",
    "chat_stream",
    "vision",
    "documents",
    "search",
    "ask",
    "ask_stream",
    "other_api",
)
_EXACT_HTTP_GROUPS = {
    "/health": "health",
    "/api/v1/chat": "chat",
    "/api/v1/chat/stream": "chat_stream",
    "/api/v1/vision": "vision",
    "/api/v1/documents": "documents",
    "/api/v1/search": "search",
    "/api/v1/ask": "ask",
    "/api/v1/ask/stream": "ask_stream",
}
_EXCLUDED_PATHS = {
    "/api/v1/admin/metrics",
    "/api/v1/admin/context",
    "/api/v1/workspace/context",
}
LATENCY_BOUNDS_MS = (10, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000)
HTTP_OUTCOMES = ("2xx", "3xx", "4xx", "5xx", "other", "incomplete")
CHAT_MODES = (
    "general",
    "documents",
    "web",
    "combined",
    "research",
    "research_library",
    "agent",
    "agent_native",
    "agent_mcp",
)
AGENT_MODES = ("agent", "agent_native", "agent_mcp")
ROUTING_REASONS = (
    "document_selection",
    "document_intent",
    "mcp_intent",
    "computation_intent",
    "web_intent",
    "general_default",
    "agent_followup",
)
TOOL_NAMES = ("calculate", "describe_numbers", "convert_units")
ToolStatus = Literal["completed", "rejected"]


def http_group(path: str) -> str | None:
    """Map paths to fixed labels. Never retain raw routes, IDs or query strings."""
    if path in _EXCLUDED_PATHS:
        return None
    if path in _EXACT_HTTP_GROUPS:
        return _EXACT_HTTP_GROUPS[path]
    if path.startswith("/api/v1/documents/"):
        return "documents"
    return "other_api" if path.startswith("/api/v1/") else None


@dataclass(slots=True)
class _HttpCounts:
    outcomes: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(HTTP_OUTCOMES, 0)
    )
    limited: int = 0
    elapsed_sum_ms: float = 0.0
    elapsed_max_ms: float = 0.0
    buckets: list[int] = field(
        default_factory=lambda: [0] * (len(LATENCY_BOUNDS_MS) + 1)
    )

    def record(self, status: int | None, completed: bool, duration_ms: float) -> None:
        outcome = (
            "incomplete" if not completed or status is None else f"{status // 100}xx"
        )
        if outcome not in self.outcomes:
            outcome = "other"
        self.outcomes[outcome] += 1
        if completed and status == 429:
            self.limited += 1
        self.elapsed_sum_ms += duration_ms
        self.elapsed_max_ms = max(self.elapsed_max_ms, duration_ms)
        index = next(
            (i for i, bound in enumerate(LATENCY_BOUNDS_MS) if duration_ms <= bound),
            len(LATENCY_BOUNDS_MS),
        )
        self.buckets[index] += 1

    def snapshot(self) -> dict[str, object]:
        total = sum(self.outcomes.values())
        upper: int | None = None
        if total:
            rank = math.ceil(total * 0.95)
            cumulative = 0
            for index, count in enumerate(self.buckets):
                cumulative += count
                if cumulative >= rank:
                    if index < len(LATENCY_BOUNDS_MS):
                        upper = LATENCY_BOUNDS_MS[index]
                    break
        return {
            "requests": total,
            "outcomes": self.outcomes.copy(),
            "rate_limited": self.limited,
            "mean_ms": round(self.elapsed_sum_ms / total, 3) if total else None,
            "max_ms": round(self.elapsed_max_ms, 3) if total else None,
            # null for empty groups OR for a percentile in the overflow bucket.
            # The count distinguishes those cases.
            "p95_upper_ms": upper,
            "latency_buckets": list(self.buckets),
        }


class OperationsMetrics:
    """One instance per application; snapshots are atomic and detached."""

    def __init__(self) -> None:
        self._started = monotonic()
        self._lock = Lock()
        self._http = {label: _HttpCounts() for label in HTTP_GROUPS}
        self._chat = {mode: {"answered": 0, "not_answered": 0} for mode in CHAT_MODES}
        self._routing = dict.fromkeys(ROUTING_REASONS, 0)
        self._agent = {
            mode: {"results": 0, "model_calls": 0, "tool_attempts": 0}
            for mode in AGENT_MODES
        }
        self._tools = {name: {"completed": 0, "rejected": 0} for name in TOOL_NAMES}
        self._chat_stream_errors = 0

    def record_http(
        self, group: str, status: int | None, completed: bool, duration_ms: float
    ) -> None:
        if group not in self._http or not math.isfinite(duration_ms) or duration_ms < 0:
            return
        with self._lock:
            self._http[group].record(status, completed, duration_ms)

    def record_chat(
        self,
        *,
        mode: str,
        answered: bool,
        routing_reason: str | None,
        agent_model_calls: int,
        tool_steps: tuple[tuple[str, ToolStatus], ...],
    ) -> None:
        if mode not in self._chat:
            return
        with self._lock:
            self._chat[mode]["answered" if answered else "not_answered"] += 1
            if routing_reason is not None and routing_reason in self._routing:
                self._routing[routing_reason] += 1
            if mode in self._agent:
                self._agent[mode]["results"] += 1
                self._agent[mode]["model_calls"] += agent_model_calls
                for tool, status in tool_steps:
                    if tool in self._tools and status in self._tools[tool]:
                        self._tools[tool][status] += 1
                        self._agent[mode]["tool_attempts"] += 1

    def record_chat_stream_error(self) -> None:
        with self._lock:
            self._chat_stream_errors += 1

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "schema_version": 1,
                "scope": "process",
                "uptime_seconds": max(0, int(monotonic() - self._started)),
                "latency_bounds_ms": list(LATENCY_BOUNDS_MS),
                "http": {
                    group: counts.snapshot() for group, counts in self._http.items()
                },
                "chat": {mode: row.copy() for mode, row in self._chat.items()},
                "routing": self._routing.copy(),
                "agent": {mode: row.copy() for mode, row in self._agent.items()},
                "tools": {name: row.copy() for name, row in self._tools.items()},
                "chat_stream_errors": self._chat_stream_errors,
            }
