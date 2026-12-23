"""Native reservations are conservative and cannot enable arbitrary tools."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from nexusai.core.config import Settings
from nexusai.core.exceptions import UsageUnavailableError
from nexusai.domain.interfaces.tool_model import provider_tools
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger


class NativeToolMeterTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        config = Settings(
            environment="production",
            data_dir=path,
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
            usage_limits_enabled=True,
            cloud_enabled=True,
            usage_input_reservation_tokens=1024,
            usage_input_rate_microusd=1_000_000,
            usage_output_rate_microusd=2_000_000,
            usage_web_rate_microusd=10_000,
        )
        self.ledger = SQLiteUsageLedger(path / "usage.sqlite3", "account", config)

    def payload(self):
        return {
            "instructions": "Native tool test",
            "input": [
                {"type": "message", "role": "user", "content": "Calculate."},
                {"type": "reasoning", "encrypted_content": "x" * 2000},
                {"type": "function_call", "call_id": "call_1"},
                {"type": "function_call_output", "call_id": "call_1", "output": "5"},
            ],
            "tools": provider_tools(),
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "max_output_tokens": 4000,
        }

    def test_reserves_all_serialized_context_and_no_web(self):
        payload = self.payload()
        reservation = self.ledger.reserve(payload)
        expected_inputs = len(payload["instructions"].encode("utf-8")) + sum(
            len(json.dumps(payload[key], ensure_ascii=False).encode("utf-8"))
            for key in ("input", "tools")
        )
        totals = self.ledger.summary()["monthly"]
        self.assertEqual(totals["accounted_tokens"], expected_inputs + 4000)
        self.assertEqual(totals["estimated_microusd"], expected_inputs + 8000)
        reservation.settle(
            {
                "status": "completed",
                "usage": {"input_tokens": 10, "output_tokens": 20},
                "output": [{"type": "function_call"}],
            }
        )
        totals = self.ledger.summary()["monthly"]
        self.assertEqual(totals["estimated_microusd"], 50)
        self.assertEqual(totals["web_calls"], 0)
        self.assertEqual(totals["cloud_calls"], 1)

    def test_rejects_unsupported_native_payload_before_reservation(self):
        forged = provider_tools()
        forged[0]["name"] = "shell"
        for overrides in (
            {"tools": forged},
            {"tools": [*provider_tools(), {"type": "web_search"}]},
            {"parallel_tool_calls": True},
            {"tool_choice": "required"},
            {"input": "unstructured"},
            {"input": [{"type": "mcp_call"}]},
            {"input": [{"type": "reasoning", "encrypted_content": "x" * 256001}]},
        ):
            with (
                self.subTest(keys=list(overrides)),
                self.assertRaises(UsageUnavailableError),
            ):
                self.ledger.reserve({**self.payload(), **overrides})
        self.assertEqual(self.ledger.summary()["monthly"]["cloud_calls"], 0)

    def test_existing_web_and_vision_reservations_remain_supported(self):
        common = {
            "instructions": "System",
            "max_output_tokens": 4000,
        }
        self.ledger.reserve(
            {
                **common,
                "input": "Question",
                "tools": [{"type": "web_search"}],
                "max_tool_calls": 3,
            }
        )
        self.ledger.reserve(
            {
                **common,
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": "Question"},
                            {
                                "type": "input_image",
                                "image_url": "data:image/png;base64,AA==",
                            },
                        ],
                    }
                ],
            }
        )
        totals = self.ledger.summary()["monthly"]
        self.assertEqual(totals["accounted_tokens"], 10048)
        self.assertEqual(totals["estimated_microusd"], 48048)
