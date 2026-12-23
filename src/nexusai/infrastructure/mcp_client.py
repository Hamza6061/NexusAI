"""Restricted MCP stdio client for the fixed packaged unit-conversion server."""

import json
import math
import os
import selectors
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import BinaryIO, cast

from nexusai.core.exceptions import ModelUnavailableError
from nexusai.mcp_units import (
    CONNECTOR_ID,
    MAX_FRAME,
    PROTOCOL_VERSION,
    TOOL_NAME,
    descriptor,
    parse_frame,
    validate_arguments,
)

_TIMEOUT = 5.0


class _Session:
    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._input = cast(BinaryIO, process.stdin)
        self._output = cast(BinaryIO, process.stdout)
        self._buffer = bytearray()
        self._deadline = monotonic() + _TIMEOUT
        self._next_id = 1
        os.set_blocking(self._input.fileno(), False)
        os.set_blocking(self._output.fileno(), False)

    def _wait(self, stream: BinaryIO, event: int) -> None:
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise ModelUnavailableError("MCP connector timed out.")
        with selectors.DefaultSelector() as selector:
            selector.register(stream, event)
            if not selector.select(remaining):
                raise ModelUnavailableError("MCP connector timed out.")

    def _write(self, message: dict[str, object]) -> None:
        pending = json.dumps(message, allow_nan=False).encode("utf-8") + b"\n"
        if len(pending) > MAX_FRAME:
            raise ModelUnavailableError("MCP request exceeds limit.")
        while pending:
            self._wait(self._input, selectors.EVENT_WRITE)
            try:
                count = os.write(self._input.fileno(), pending)
            except BlockingIOError:
                continue
            if not count:
                raise ModelUnavailableError("MCP connector closed.")
            pending = pending[count:]

    def _read(self) -> dict[str, object]:
        while True:
            boundary = self._buffer.find(b"\n")
            if boundary >= 0:
                raw = bytes(self._buffer[:boundary])
                del self._buffer[: boundary + 1]
                return parse_frame(raw)
            if len(self._buffer) >= MAX_FRAME:
                raise ModelUnavailableError("MCP response exceeds limit.")
            self._wait(self._output, selectors.EVENT_READ)
            try:
                chunk = os.read(self._output.fileno(), MAX_FRAME - len(self._buffer))
            except BlockingIOError:
                continue
            if not chunk:
                raise ModelUnavailableError("MCP connector closed.")
            self._buffer.extend(chunk)

    def request(self, method: str, params: dict[str, object]) -> dict[str, object]:
        identifier = self._next_id
        self._next_id += 1
        self._write(
            {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}
        )
        response = self._read()
        if (
            response.get("jsonrpc") != "2.0"
            or type(response.get("id")) is not int
            or response.get("id") != identifier
            or set(response) != {"jsonrpc", "id", "result"}
            or not isinstance(response.get("result"), dict)
        ):
            raise ModelUnavailableError("Invalid MCP connector response.")
        return cast(dict[str, object], response["result"])

    def discover(self) -> None:
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "NexusAI", "version": "1.0"},
            },
        )
        server = result.get("serverInfo")
        capabilities = result.get("capabilities")
        if (
            result.get("protocolVersion") != PROTOCOL_VERSION
            or not isinstance(server, dict)
            or server.get("name") != CONNECTOR_ID
            or not isinstance(capabilities, dict)
            or not isinstance(capabilities.get("tools"), dict)
        ):
            raise ModelUnavailableError("Unapproved MCP connector.")
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        found = self.request("tools/list", {})
        # Descriptions and schemas from an MCP server are untrusted metadata.
        # Only an exact match to the locally authored registry is authorized.
        if found != {"tools": [descriptor()]}:
            raise ModelUnavailableError("MCP tool discovery differs from policy.")


@contextmanager
def _connect() -> Iterator[_Session]:
    # Fixed absolute executable/script. No user-supplied command, URL or flags.
    # Isolated Python ignores external PYTHONPATH and user site packages.
    script = Path(__file__).resolve().parents[1] / "mcp_units.py"
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-u", str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            cwd=script.parent,
            bufsize=0,
        ) as process:
            try:
                session = _Session(process)
                session.discover()
                yield session
            finally:
                # Close stdin for normal MCP shutdown; terminate if the peer
                # does not exit promptly, including after malformed output.
                if process.stdin is not None:
                    process.stdin.close()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
        raise ModelUnavailableError("MCP connector unavailable.") from error


def convert_units(arguments: dict[str, object]) -> dict[str, object]:
    """Validate, discover, invoke and verify one approved MCP result."""
    value, source, target = validate_arguments(arguments)
    with _connect() as session:
        result = session.request(
            "tools/call",
            {
                "name": TOOL_NAME,
                "arguments": {"value": value, "from_unit": source, "to_unit": target},
            },
        )
        structured = result.get("structuredContent")
        if (
            result.get("isError") is not False
            or not isinstance(structured, dict)
            or set(structured) != {"value", "from_unit", "to_unit", "converted_value"}
            or structured.get("value") != value
            or structured.get("from_unit") != source
            or structured.get("to_unit") != target
        ):
            raise ModelUnavailableError("Invalid MCP conversion result.")
        converted = structured.get("converted_value")
        if (
            isinstance(converted, bool)
            or not isinstance(converted, (int, float))
            or not 0 <= converted <= 1e16
            or not math.isfinite(converted)
        ):
            raise ModelUnavailableError("Invalid MCP converted value.")
        # Do not replay untrusted text content or server instructions.
        return {
            "value": value,
            "from_unit": source,
            "to_unit": target,
            "converted_value": converted,
        }
