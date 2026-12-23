"""Exercise persistent, transactional accounting without provider calls."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from nexusai.core.config import Settings
from nexusai.core.exceptions import UsageLimitError, UsageUnavailableError
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger

PAYLOAD = {"instructions": "System", "input": "Question", "max_output_tokens": 4000}
OBSERVED = {
    "status": "completed",
    "usage": {"input_tokens": 10, "output_tokens": 20},
    "output": [],
}


def configuration(tmp_path, **overrides):
    return Settings(
        **{
            "environment": "production",
            "data_dir": tmp_path,
            "private_accounts_enabled": True,
            "tenant_workspaces_enabled": True,
            "usage_limits_enabled": True,
            "cloud_enabled": True,
            "usage_input_reservation_tokens": 1024,
            "usage_input_rate_microusd": 1_000_000,
            "usage_output_rate_microusd": 2_000_000,
            "usage_web_rate_microusd": 10_000,
            **overrides,
        }
    )


def ledger(tmp_path, account="a", *, config=None, **kwargs):
    return SQLiteUsageLedger(
        tmp_path / "usage" / "usage.sqlite3",
        account,
        config or configuration(tmp_path),
        **kwargs,
    )


def test_usage_configuration_requires_tenants_and_rates(tmp_path):
    with pytest.raises(ValidationError):
        configuration(tmp_path, tenant_workspaces_enabled=False)
    with pytest.raises(ValidationError):
        configuration(tmp_path, usage_input_rate_microusd=0)
    assert configuration(tmp_path, cloud_enabled=False, usage_input_rate_microusd=0)


def test_reservations_reconcile_once_and_survive_restart(tmp_path):
    a = ledger(tmp_path)
    first = a.reserve(PAYLOAD)
    second = a.reserve(
        {
            **PAYLOAD,
            "tools": [{"type": "web_search"}],
            "max_tool_calls": 3,
        }
    )
    before = a.summary()["monthly"]
    assert before["cloud_calls"] == 2
    assert before["uncertain_calls"] == 2
    assert before["accounted_tokens"] == 10_048
    assert before["estimated_microusd"] == 48_048

    first.settle(OBSERVED)
    first.settle({**OBSERVED, "usage": {"input_tokens": 999, "output_tokens": 999}})
    second.settle(
        {
            **OBSERVED,
            "output": [{"type": "web_search_call"}, {"type": "web_search_call"}],
        }
    )
    after = ledger(tmp_path).summary()["monthly"]
    assert after["cloud_calls"] == 2
    assert after["uncertain_calls"] == 0
    assert after["input_tokens"] == 20
    assert after["output_tokens"] == 40
    assert after["web_calls"] == 2
    assert after["accounted_tokens"] == 60
    assert after["estimated_microusd"] == 20_100
    assert ledger(tmp_path, "b").summary()["monthly"]["cloud_calls"] == 0


def test_missing_failed_or_invalid_usage_keeps_reservations(tmp_path):
    a = ledger(tmp_path)
    for response in (
        None,
        {},
        {**OBSERVED, "status": "incomplete"},
        {**OBSERVED, "usage": {"input_tokens": True, "output_tokens": 2}},
        {**OBSERVED, "usage": {"input_tokens": -1, "output_tokens": 2}},
        {**OBSERVED, "usage": {"input_tokens": 1}},
        {**OBSERVED, "output": [None]},
        {**OBSERVED, "usage": {"input_tokens": 0, "output_tokens": 0}},
    ):
        reservation = a.reserve(PAYLOAD)
        reservation.settle(response)
    report = a.summary()["monthly"]
    assert report["uncertain_calls"] == 8
    assert report["accounted_tokens"] == 8 * 5024
    assert report["estimated_microusd"] == 8 * 9024
    assert report["input_tokens"] == 0


def test_calendar_days_months_and_late_settlement(tmp_path):
    now = [datetime(2027, 1, 31, 23, 59, tzinfo=UTC)]
    config = configuration(
        tmp_path,
        usage_requests_per_day=1,
        usage_requests_per_month=2,
        usage_research_per_day=1,
    )
    a = ledger(tmp_path, config=config, clock=lambda: now[0])
    a.admit_request()
    a.admit_request(research=True)
    with pytest.raises(UsageLimitError):
        a.admit_request()
    with pytest.raises(UsageLimitError):
        a.admit_request(research=True)
    reserved = a.reserve(PAYLOAD)
    now[0] = datetime(2027, 2, 1, tzinfo=UTC)
    reserved.settle(OBSERVED)
    assert a.summary()["monthly"]["cloud_calls"] == 0
    assert a.summary()["daily"]["requests"] == 0
    a.admit_request()
    now[0] = datetime(2027, 2, 2, tzinfo=UTC)
    a.admit_request()
    now[0] = datetime(2027, 2, 3, tzinfo=UTC)
    with pytest.raises(UsageLimitError):
        a.admit_request()
    assert a.summary()["daily"]["requests"] == 0  # no partial daily charge
    now[0] = datetime(2027, 1, 31, tzinfo=UTC)
    assert a.summary()["monthly"]["accounted_tokens"] == 30


def test_concurrent_global_reservations_cannot_double_spend(tmp_path):
    config = configuration(tmp_path, usage_global_budget_microusd=9024)

    def attempt(owner):
        try:
            ledger(tmp_path, owner, config=config).reserve(PAYLOAD)
            return True
        except UsageLimitError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(attempt, [str(value) for value in range(8)]))
    assert outcomes.count(True) == 1
    assert outcomes.count(False) == 7


def test_concurrent_request_admissions_are_atomic(tmp_path):
    config = configuration(tmp_path, usage_requests_per_day=2)

    def attempt(_):
        try:
            ledger(tmp_path, config=config).admit_request()
            return True
        except UsageLimitError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(attempt, range(8)))
    assert outcomes.count(True) == 2
    assert ledger(tmp_path, config=config).summary()["monthly"]["requests"] == 2


def test_account_budgets_tokens_and_cloud_limits(tmp_path):
    for directory, override in (
        ("calls_day", {"usage_cloud_calls_per_day": 1}),
        ("calls_month", {"usage_cloud_calls_per_month": 1}),
        ("tokens_day", {"usage_tokens_per_day": 5024}),
        ("tokens_month", {"usage_tokens_per_month": 5024}),
        ("cost", {"usage_account_budget_microusd": 9024}),
    ):
        root = tmp_path / directory
        a = ledger(root, config=configuration(root, **override))
        a.reserve(PAYLOAD)
        with pytest.raises(UsageLimitError):
            a.reserve(PAYLOAD)
        assert a.summary()["monthly"]["cloud_calls"] == 1
        ledger(root, "other", config=configuration(root, **override)).reserve(PAYLOAD)


def test_reported_cost_above_reservation_blocks_future_calls(tmp_path):
    a = ledger(
        tmp_path, config=configuration(tmp_path, usage_account_budget_microusd=20_000)
    )
    reservation = a.reserve(PAYLOAD)
    reservation.settle(
        {**OBSERVED, "usage": {"input_tokens": 50_000, "output_tokens": 20}}
    )
    assert a.summary()["monthly"]["estimated_microusd"] == 50_040
    with pytest.raises(UsageLimitError):
        a.reserve(PAYLOAD)


def test_unbounded_or_unsupported_payloads_and_storage_fail_closed(tmp_path):
    a = ledger(tmp_path)
    for payload in (
        {},
        {**PAYLOAD, "max_output_tokens": True},
        {**PAYLOAD, "tools": [{"type": "unknown"}]},
        {**PAYLOAD, "tools": [{"type": "web_search"}], "max_tool_calls": 4},
        {**PAYLOAD, "input": {"invalid": True}},
    ):
        with pytest.raises(UsageUnavailableError):
            a.reserve(payload)
    assert a.summary()["monthly"]["cloud_calls"] == 0
    broken = tmp_path / "file"
    broken.write_text("not a directory")
    with pytest.raises(UsageUnavailableError):
        SQLiteUsageLedger(
            broken / "usage.sqlite3", "a", configuration(tmp_path)
        ).reserve(PAYLOAD)
