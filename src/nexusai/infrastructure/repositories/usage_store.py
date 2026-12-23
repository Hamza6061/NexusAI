"""Durable, atomic per-account and deployment-wide inference accounting."""

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from nexusai.core.config import Settings
from nexusai.core.exceptions import UsageLimitError, UsageUnavailableError
from nexusai.domain.interfaces.tool_model import MAX_NATIVE_INPUT_BYTES, provider_tools

# Bound provider integers before arithmetic and SQLite inserts.
MAX_OBSERVED_TOKENS = 10_000_000
MAX_OBSERVED_WEB_CALLS = 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS account_requests (
    account_id TEXT NOT NULL,
    period TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    deep_research INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, period)
);
CREATE TABLE IF NOT EXISTS cloud_attempts (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    day TEXT NOT NULL,
    month TEXT NOT NULL,
    accounted_tokens INTEGER NOT NULL,
    estimated_microusd INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    web_calls INTEGER
);
CREATE INDEX IF NOT EXISTS cloud_account_day ON cloud_attempts(account_id, day);
CREATE INDEX IF NOT EXISTS cloud_account_month ON cloud_attempts(account_id, month);
CREATE INDEX IF NOT EXISTS cloud_global_month ON cloud_attempts(month);
"""


@dataclass(frozen=True, slots=True)
class UsageTotals:
    requests: int
    deep_research: int
    cloud_calls: int
    input_tokens: int
    output_tokens: int
    web_calls: int
    accounted_tokens: int
    estimated_microusd: int
    uncertain_calls: int


@dataclass(frozen=True, slots=True)
class _Rates:
    input_rate: int
    output_rate: int
    web_rate: int

    def cost(self, inputs: int, outputs: int, web_calls: int) -> int:
        # Round upward without floats. Rates are snapshots at call admission.
        return (
            inputs * self.input_rate + outputs * self.output_rate + 999_999
        ) // 1_000_000 + web_calls * self.web_rate


def _nonnegative_integer(value: object, maximum: int) -> bool:
    return (
        isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= maximum
    )


def _observed_usage(response: object) -> tuple[int, int, int] | None:
    """Only complete, explicitly reported, well-formed usage replaces a reserve."""
    if not isinstance(response, dict) or response.get("status") != "completed":
        return None
    usage = response.get("usage")
    output = response.get("output")
    if not isinstance(usage, dict) or not isinstance(output, list):
        return None
    inputs = usage.get("input_tokens")
    outputs = usage.get("output_tokens")
    if not _nonnegative_integer(
        inputs, MAX_OBSERVED_TOKENS
    ) or not _nonnegative_integer(outputs, MAX_OBSERVED_TOKENS):
        return None
    if (
        not isinstance(inputs, int)
        or not isinstance(outputs, int)
        or inputs + outputs == 0
    ):
        return None
    if any(not isinstance(item, dict) for item in output):
        return None
    web_calls = sum(
        1
        for item in output
        if isinstance(item, dict) and item.get("type") == "web_search_call"
    )
    if web_calls > MAX_OBSERVED_WEB_CALLS:
        return None
    return inputs, outputs, web_calls


def _text_bytes(payload: dict[str, object]) -> int:
    instructions = payload.get("instructions")
    value = payload.get("input")
    if not isinstance(instructions, str):
        raise UsageUnavailableError("Missing metered instructions.")
    size = len(instructions.encode("utf-8"))
    if isinstance(value, str):
        return size + len(value.encode("utf-8"))
    if not isinstance(value, list):
        raise UsageUnavailableError("Unsupported metered input.")
    if payload.get("tools") in (provider_tools(), provider_tools(include_mcp=True)):
        # Charge every byte of the bounded native history and tool descriptors,
        # including opaque reasoning replay. This is deliberately conservative.
        if not 1 <= len(value) <= 64 or any(
            not isinstance(item, dict)
            or item.get("type")
            not in (
                "message",
                "reasoning",
                "function_call",
                "function_call_output",
            )
            for item in value
        ):
            raise UsageUnavailableError("Unsupported metered native input.")
        try:
            input_size = len(
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            )
            tool_size = len(
                json.dumps(
                    payload["tools"], ensure_ascii=False, allow_nan=False
                ).encode("utf-8")
            )
        except (ValueError, RecursionError) as error:
            raise UsageUnavailableError("Invalid metered native input.") from error
        if input_size > MAX_NATIVE_INPUT_BYTES:
            raise UsageUnavailableError("Native input exceeds reservation limit.")
        return size + input_size + tool_size
    # Vision: count textual input plus the configured fixed input reservation;
    # base64 bytes are not a model's image-token count.
    for message in value:
        if not isinstance(message, dict) or not isinstance(
            message.get("content"), list
        ):
            raise UsageUnavailableError("Unsupported metered message.")
        for part in message["content"]:
            if not isinstance(part, dict):
                raise UsageUnavailableError("Unsupported metered input part.")
            if part.get("type") == "input_text" and isinstance(part.get("text"), str):
                size += len(part["text"].encode("utf-8"))
            elif part.get("type") != "input_image":
                raise UsageUnavailableError("Unsupported metered input type.")
    return size


@dataclass(frozen=True, slots=True)
class UsageReservation:
    ledger: "SQLiteUsageLedger"
    attempt_id: str
    rates: _Rates

    def settle(self, response: object) -> None:
        observed = _observed_usage(response)
        if observed is not None:
            self.ledger.settle(self.attempt_id, self.rates, *observed)


class SQLiteUsageLedger:
    """One protected ledger shared across accounts for atomic global budgets."""

    def __init__(
        self,
        path: Path,
        account_id: str,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.path = path
        self.account_id = account_id
        self.settings = settings
        self.clock = clock

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                descriptor = os.open(
                    self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            with closing(sqlite3.connect(self.path, timeout=5.0)) as db:
                db.executescript(SCHEMA)
                with db:
                    yield db
        except (sqlite3.Error, OSError) as error:
            raise UsageUnavailableError("Unable to update the usage ledger.") from error

    def _periods(self) -> tuple[str, str]:
        now = self.clock().astimezone(UTC)
        return now.date().isoformat(), now.strftime("%Y-%m")

    def _totals(self, db: sqlite3.Connection, period: str) -> UsageTotals:
        counts = db.execute(
            """
            SELECT requests, deep_research FROM account_requests
            WHERE account_id=? AND period=?
            """,
            (self.account_id, period),
        ).fetchone() or (0, 0)
        # Only constant SQL is selected; all user/account data is bound.
        period_clause = "day=?" if len(period) == 10 else "month=?"
        cloud = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(input_tokens),0), "
            "COALESCE(SUM(output_tokens),0), COALESCE(SUM(web_calls),0), "
            "COALESCE(SUM(accounted_tokens),0), COALESCE(SUM(estimated_microusd),0), "
            "COUNT(*)-COUNT(input_tokens) FROM cloud_attempts "
            "WHERE account_id=? AND " + period_clause,
            (self.account_id, period),
        ).fetchone()
        return UsageTotals(*(int(value) for value in (*counts, *cloud)))

    def admit_request(self, *, research: bool = False) -> None:
        """Charge an admitted operation even if downstream work fails."""
        day, month = self._periods()
        config = self.settings
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for period, cap, research_cap in (
                (day, config.usage_requests_per_day, config.usage_research_per_day),
                (
                    month,
                    config.usage_requests_per_month,
                    config.usage_research_per_month,
                ),
            ):
                totals = self._totals(db, period)
                if (
                    totals.deep_research >= research_cap
                    if research
                    else totals.requests >= cap
                ):
                    raise UsageLimitError()
            # Research is a supplementary counter; the middleware has already
            # admitted and charged the overall request.
            for period in (day, month):
                db.execute(
                    """
                    INSERT INTO account_requests(account_id,period,requests,deep_research)
                    VALUES(?,?,?,?)
                    ON CONFLICT(account_id,period) DO UPDATE SET
                        requests=requests+excluded.requests,
                        deep_research=deep_research+excluded.deep_research
                    """,
                    (self.account_id, period, int(not research), int(research)),
                )

    def reserve(self, payload: dict[str, object]) -> UsageReservation:
        """Reserve cloud tokens and estimated cost before sending any bytes."""
        config = self.settings
        rates = _Rates(
            config.usage_input_rate_microusd,
            config.usage_output_rate_microusd,
            config.usage_web_rate_microusd,
        )
        if min(rates.input_rate, rates.output_rate, rates.web_rate) <= 0:
            raise UsageUnavailableError("Cloud pricing estimates are not configured.")
        maximum_output = payload.get("max_output_tokens")
        if (
            not isinstance(maximum_output, int)
            or isinstance(maximum_output, bool)
            or not 1 <= maximum_output <= MAX_OBSERVED_TOKENS
        ):
            raise UsageUnavailableError("Missing bounded output allowance.")
        tools = payload.get("tools")
        web_calls = 0
        if tools in (provider_tools(), provider_tools(include_mcp=True)):
            if tools == provider_tools(include_mcp=True) and not config.mcp_enabled:
                raise UsageUnavailableError("MCP connector is disabled.")
            if (
                payload.get("parallel_tool_calls") is not False
                or payload.get("tool_choice") not in ("auto", "none")
                or not isinstance(payload.get("input"), list)
            ):
                raise UsageUnavailableError("Missing bounded native tool policy.")
        elif tools is not None:
            if tools != [{"type": "web_search"}]:
                raise UsageUnavailableError("Unsupported metered tool.")
            maximum_tools = payload.get("max_tool_calls")
            if (
                not isinstance(maximum_tools, int)
                or isinstance(maximum_tools, bool)
                or not 1 <= maximum_tools <= 3
            ):
                raise UsageUnavailableError("Missing bounded search allowance.")
            web_calls = maximum_tools
        inputs = max(config.usage_input_reservation_tokens, _text_bytes(payload))
        tokens = inputs + maximum_output
        estimated = rates.cost(inputs, maximum_output, web_calls)
        day, month = self._periods()
        attempt = uuid4().hex
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for period, calls_cap, token_cap in (
                (day, config.usage_cloud_calls_per_day, config.usage_tokens_per_day),
                (
                    month,
                    config.usage_cloud_calls_per_month,
                    config.usage_tokens_per_month,
                ),
            ):
                totals = self._totals(db, period)
                if (
                    totals.cloud_calls >= calls_cap
                    or totals.accounted_tokens + tokens > token_cap
                ):
                    raise UsageLimitError()
                if (
                    period == month
                    and totals.estimated_microusd + estimated
                    > config.usage_account_budget_microusd
                ):
                    raise UsageLimitError()
            global_used = db.execute(
                "SELECT COALESCE(SUM(estimated_microusd),0) FROM cloud_attempts WHERE month=?",
                (month,),
            ).fetchone()[0]
            if int(global_used) + estimated > config.usage_global_budget_microusd:
                raise UsageLimitError()
            db.execute(
                """
                INSERT INTO cloud_attempts(id,account_id,day,month,accounted_tokens,estimated_microusd)
                VALUES(?,?,?,?,?,?)
                """,
                (attempt, self.account_id, day, month, tokens, estimated),
            )
        return UsageReservation(self, attempt, rates)

    def settle(
        self, attempt: str, rates: _Rates, inputs: int, outputs: int, web_calls: int
    ) -> None:
        # Preserve admission-period attribution even when a response arrives
        # after midnight. Duplicate settlement cannot alter a completed row.
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                UPDATE cloud_attempts SET input_tokens=?, output_tokens=?, web_calls=?,
                    accounted_tokens=?, estimated_microusd=?
                WHERE id=? AND account_id=? AND input_tokens IS NULL
                """,
                (
                    inputs,
                    outputs,
                    web_calls,
                    inputs + outputs,
                    rates.cost(inputs, outputs, web_calls),
                    attempt,
                    self.account_id,
                ),
            )

    def summary(self) -> dict[str, object]:
        day, month = self._periods()
        config = self.settings
        with self._connect() as db:
            db.execute("BEGIN")
            daily = self._totals(db, day)
            monthly = self._totals(db, month)
        return {
            "enabled": True,
            "day_utc": day,
            "month_utc": month,
            "daily": asdict(daily),
            "monthly": asdict(monthly),
            "limits": {
                "requests_per_day": config.usage_requests_per_day,
                "requests_per_month": config.usage_requests_per_month,
                "research_per_day": config.usage_research_per_day,
                "research_per_month": config.usage_research_per_month,
                "cloud_calls_per_day": config.usage_cloud_calls_per_day,
                "cloud_calls_per_month": config.usage_cloud_calls_per_month,
                "tokens_per_day": config.usage_tokens_per_day,
                "tokens_per_month": config.usage_tokens_per_month,
                "account_budget_microusd": config.usage_account_budget_microusd,
            },
        }

    def deployment_summary(self) -> dict[str, object]:
        """Global aggregates, including retired account reservations."""
        day, month = self._periods()
        with self._connect() as db:
            db.execute("BEGIN")
            counts = db.execute(
                "SELECT COALESCE(SUM(requests),0), COALESCE(SUM(deep_research),0) "
                "FROM account_requests WHERE period=?",
                (month,),
            ).fetchone()
            cloud = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(input_tokens),0), "
                "COALESCE(SUM(output_tokens),0), COALESCE(SUM(web_calls),0), "
                "COALESCE(SUM(accounted_tokens),0), COALESCE(SUM(estimated_microusd),0), "
                "COUNT(*)-COUNT(input_tokens) FROM cloud_attempts WHERE month=?",
                (month,),
            ).fetchone()
        totals = UsageTotals(*(int(value) for value in (*counts, *cloud)))
        return {
            "day_utc": day,
            "month_utc": month,
            "monthly": asdict(totals),
            "global_budget_microusd": self.settings.usage_global_budget_microusd,
        }
