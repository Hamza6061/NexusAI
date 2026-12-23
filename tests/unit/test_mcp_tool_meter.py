"""Only configured MCP descriptors may enter metered native inference."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from nexusai.core.config import Settings
from nexusai.core.exceptions import UsageUnavailableError
from nexusai.domain.interfaces.tool_model import provider_tools
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger


class McpToolMeterTests(unittest.TestCase):
    def test_opt_in_and_exact_schema(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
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
            payload = {
                "instructions": "MCP tool test",
                "input": [{"type": "message", "role": "user", "content": "Convert."}],
                "tools": provider_tools(include_mcp=True),
                "parallel_tool_calls": False,
                "tool_choice": "auto",
                "max_output_tokens": 4000,
            }
            ledger = SQLiteUsageLedger(path / "usage.sqlite3", "account", config)
            with self.assertRaises(UsageUnavailableError):
                ledger.reserve(payload)
            enabled = SQLiteUsageLedger(
                path / "usage.sqlite3",
                "account",
                config.model_copy(update={"mcp_enabled": True}),
            )
            forged = provider_tools(include_mcp=True)
            forged[-1]["name"] = "shell"
            with self.assertRaises(UsageUnavailableError):
                enabled.reserve({**payload, "tools": forged})
            self.assertEqual(enabled.summary()["monthly"]["cloud_calls"], 0)
            reservation = enabled.reserve(payload)
            reservation.settle(
                {
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                    "output": [{"type": "function_call"}],
                }
            )
            report = enabled.summary()["monthly"]
            self.assertEqual(report["cloud_calls"], 1)
            self.assertEqual(report["estimated_microusd"], 50)
            self.assertEqual(report["web_calls"], 0)
