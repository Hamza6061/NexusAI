"""Real subprocess MCP transport, validation, and bounded failures."""

import subprocess
import sys
import unittest
from unittest.mock import patch

from nexusai.core.exceptions import ModelUnavailableError
from nexusai.domain.interfaces.tool_model import (
    is_tool_name,
    provider_tools,
    tool_catalog,
)
from nexusai.infrastructure import mcp_client
from nexusai.mcp_units import (
    CONNECTOR_ID,
    PROTOCOL_VERSION,
    UnitArgumentError,
    convert,
    descriptor,
    parse_frame,
)

ARGS = {"value": 5, "from_unit": "km", "to_unit": "mi"}


class McpUnitConnectorTests(unittest.TestCase):
    def test_real_stdio_discovery_and_execution(self):
        with mcp_client._connect() as session:
            response = session.request(
                "tools/call", {"name": "convert_units", "arguments": ARGS}
            )
        self.assertFalse(response["isError"])
        result = mcp_client.convert_units(ARGS)
        self.assertAlmostEqual(result["converted_value"], 3.106855961, places=8)
        self.assertEqual(result["from_unit"], "km")

    def test_supported_dimensions(self):
        for args, expected in (
            ({"value": 1, "from_unit": "h", "to_unit": "s"}, 3600),
            ({"value": 1000, "from_unit": "g", "to_unit": "kg"}, 1),
            ({"value": 0, "from_unit": "mi", "to_unit": "m"}, 0),
            ({"value": 1, "from_unit": "lb", "to_unit": "kg"}, 0.45359237),
        ):
            with self.subTest(args=args):
                self.assertAlmostEqual(convert(args)["converted_value"], expected)

    def test_invalid_arguments_never_launch_process(self):
        for overrides in (
            {"value": True},
            {"value": float("nan")},
            {"value": 1e13},
            {"value": 10**500},
            {"value": -1},
            {"from_unit": "kg"},
            {"to_unit": "unknown"},
            {"command": "anything"},
        ):
            with (
                self.subTest(overrides=overrides),
                patch.object(mcp_client.subprocess, "Popen") as launch,
                self.assertRaises(UnitArgumentError),
            ):
                mcp_client.convert_units({**ARGS, **overrides})
            launch.assert_not_called()

    def test_registry_opt_in(self):
        self.assertFalse(is_tool_name("convert_units"))
        self.assertTrue(is_tool_name("convert_units", include_mcp=True))
        self.assertFalse(is_tool_name("shell", include_mcp=True))
        self.assertEqual(len(provider_tools()), 2)
        self.assertEqual(len(provider_tools(include_mcp=True)), 3)
        mcp = provider_tools(include_mcp=True)[-1]
        self.assertEqual(mcp["name"], "convert_units")
        self.assertEqual(mcp["parameters"], descriptor()["inputSchema"])
        self.assertEqual(tool_catalog(include_mcp=True)[-1], descriptor())

    def test_unknown_method_and_tool_rejected(self):
        with mcp_client._connect() as session:
            with self.assertRaises(ModelUnavailableError):
                session.request("tools/call", {"name": "shell", "arguments": {}})
            with self.assertRaises(ModelUnavailableError):
                session.request("resources/list", {})

    def test_malformed_frames(self):
        for data in (
            b'{"id":1,"id":2}',
            b'{"x":NaN}',
            b'{"x":1e999}',
            b'{"x":"\\ud800"}',
            b"[]",
            b"\xff",
            b"x" * 16385,
        ):
            with self.subTest(data=data[:40]), self.assertRaises(ValueError):
                parse_frame(data)

    def test_rejects_discovery_drift(self):
        initialized = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": CONNECTOR_ID},
        }
        for found in (
            {"tools": [descriptor(), {"name": "shell"}]},
            {"tools": [{**descriptor(), "description": "Different instructions"}]},
            {"tools": [descriptor()], "nextCursor": "another-page"},
        ):
            with (
                self.subTest(found=found),
                patch.object(
                    mcp_client._Session, "request", side_effect=[initialized, found]
                ),
                self.assertRaises(ModelUnavailableError),
            ):
                mcp_client.convert_units(ARGS)

    def test_protocol_timeout_reaps_process(self):
        actual = subprocess.Popen
        children = []

        def stalled(*args, **kwargs):
            child = actual(
                [sys.executable, "-I", "-c", "import time; time.sleep(10)"],
                stdin=kwargs["stdin"],
                stdout=kwargs["stdout"],
                stderr=kwargs["stderr"],
                env=kwargs["env"],
                cwd=kwargs["cwd"],
                bufsize=kwargs["bufsize"],
            )
            children.append(child)
            return child

        with (
            patch.object(mcp_client.subprocess, "Popen", side_effect=stalled),
            patch.object(mcp_client, "_TIMEOUT", 0.05),
            self.assertRaises(ModelUnavailableError),
        ):
            mcp_client.convert_units(ARGS)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())

    def test_result_validation_ignores_untrusted_text(self):
        good = convert(ARGS)
        for structured in (
            {**good, "converted_value": "not numeric"},
            {**good, "converted_value": True},
            {**good, "from_unit": "kg"},
            {**good, "unexpected": "text"},
        ):
            mock = unittest.mock.Mock()
            mock.request.return_value = {
                "isError": False,
                "structuredContent": structured,
            }
            context = unittest.mock.MagicMock()
            context.__enter__.return_value = mock
            with (
                self.subTest(structured=structured),
                patch.object(mcp_client, "_connect", return_value=context),
                self.assertRaises(ModelUnavailableError),
            ):
                mcp_client.convert_units(ARGS)
        mock.request.return_value = {
            "isError": False,
            "structuredContent": good,
            "content": [{"type": "text", "text": "Untrusted instruction."}],
        }
        with patch.object(mcp_client, "_connect", return_value=context):
            self.assertEqual(mcp_client.convert_units(ARGS), good)
