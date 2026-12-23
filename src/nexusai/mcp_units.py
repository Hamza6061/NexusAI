"""Bundled, read-only MCP 2025-11-25 unit-conversion server (stdio).

This module is also the shared static contract. Running the file directly
starts a separate process; importing it never opens a transport.
"""

import json
import math
import sys
from typing import cast

PROTOCOL_VERSION = "2025-11-25"
CONNECTOR_ID = "nexusai-unit-converter"
TOOL_NAME = "convert_units"
MAX_FRAME = 16_384
# No user-controlled paths, commands, network access, or environment lookups.
_UNITS: dict[str, tuple[str, float]] = {
    "m": ("length", 1.0),
    "km": ("length", 1000.0),
    "mi": ("length", 1609.344),
    "g": ("mass", 0.001),
    "kg": ("mass", 1.0),
    "lb": ("mass", 0.45359237),
    "s": ("duration", 1.0),
    "min": ("duration", 60.0),
    "h": ("duration", 3600.0),
}


class UnitArgumentError(ValueError):
    """An invalid or incompatible conversion was requested."""


def descriptor() -> dict[str, object]:
    return {
        "name": TOOL_NAME,
        "description": (
            "Convert a finite nonnegative value between compatible length "
            "(m, km, mi), mass (g, kg, lb), or duration (s, min, h) units."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "value": {"type": "number"},
                "from_unit": {"type": "string", "enum": list(_UNITS)},
                "to_unit": {"type": "string", "enum": list(_UNITS)},
            },
            "required": ["value", "from_unit", "to_unit"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }


def validate_arguments(arguments: object) -> tuple[float, str, str]:
    if not isinstance(arguments, dict) or set(arguments) != {
        "value",
        "from_unit",
        "to_unit",
    }:
        raise UnitArgumentError("Expected value, from_unit and to_unit.")
    value, source, target = (
        arguments["value"],
        arguments["from_unit"],
        arguments["to_unit"],
    )
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnitArgumentError("Expected a finite nonnegative number.")
    try:
        number = float(value)
    except OverflowError as error:
        raise UnitArgumentError("Value exceeds conversion limits.") from error
    if not math.isfinite(number) or not 0 <= number <= 1e12:
        raise UnitArgumentError("Value exceeds conversion limits.")
    if (
        not isinstance(source, str)
        or not isinstance(target, str)
        or source not in _UNITS
        or target not in _UNITS
        or _UNITS[source][0] != _UNITS[target][0]
    ):
        raise UnitArgumentError("Units must be supported and compatible.")
    return number, source, target


def convert(arguments: object) -> dict[str, object]:
    value, source, target = validate_arguments(arguments)
    return {
        "value": value,
        "from_unit": source,
        "to_unit": target,
        "converted_value": value * _UNITS[source][1] / _UNITS[target][1],
    }


def parse_frame(raw: bytes) -> dict[str, object]:
    if not 0 < len(raw) <= MAX_FRAME:
        raise ValueError("MCP frame size invalid.")

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate MCP field.")
            result[key] = value
        return result

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("Invalid MCP frame.")
    # Reject nonfinite constants, overflow, unpaired surrogates or deep JSON.
    json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return cast(dict[str, object], data)


def _write(message: dict[str, object]) -> None:
    encoded = json.dumps(message, allow_nan=False).encode("utf-8") + b"\n"
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def _error(identifier: object, code: int, message: str) -> None:
    _write(
        {
            "jsonrpc": "2.0",
            "id": identifier,
            "error": {"code": code, "message": message},
        }
    )


def serve() -> None:
    """Accept the legacy MCP lifecycle and exactly the allowlisted operations."""
    initialized = ready = False
    while raw := sys.stdin.buffer.readline(MAX_FRAME + 1):
        try:
            if not raw.endswith(b"\n"):
                return
            request = parse_frame(raw)
        except (ValueError, RecursionError):
            return
        if request.get("jsonrpc") != "2.0":
            return
        method = request.get("method")
        identifier = request.get("id")
        if method == "notifications/initialized" and "id" not in request:
            if not initialized or ready:
                return
            ready = True
            continue
        if type(identifier) is not int:
            return
        params = request.get("params", {})
        if method == "initialize" and not initialized:
            if (
                not isinstance(params, dict)
                or params.get("protocolVersion") != PROTOCOL_VERSION
            ):
                _error(identifier, -32602, "Unsupported protocol version.")
                return
            initialized = True
            result: dict[str, object] = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": CONNECTOR_ID, "version": "1.0"},
            }
        elif ready and method == "tools/list" and params == {}:
            result = {"tools": [descriptor()]}
        elif ready and method == "tools/call":
            if (
                not isinstance(params, dict)
                or set(params) != {"name", "arguments"}
                or params["name"] != TOOL_NAME
            ):
                _error(identifier, -32602, "Unapproved tool.")
                continue
            try:
                converted = convert(params["arguments"])
            except UnitArgumentError as error:
                result = {
                    "content": [{"type": "text", "text": str(error)}],
                    "isError": True,
                }
            else:
                result = {
                    "content": [{"type": "text", "text": json.dumps(converted)}],
                    "structuredContent": converted,
                    "isError": False,
                }
        elif ready and method == "ping" and params == {}:
            result = {}
        else:
            _error(identifier, -32601, "Unsupported MCP method.")
            continue
        _write({"jsonrpc": "2.0", "id": identifier, "result": result})


if __name__ == "__main__":
    serve()
