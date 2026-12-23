"""Provider-neutral contract for bounded local function calling."""

from dataclasses import dataclass
from typing import Literal, Protocol, TypeGuard

from nexusai.domain.interfaces.language_model import GenerationResult
from nexusai.mcp_units import TOOL_NAME, descriptor

ToolName = Literal["calculate", "describe_numbers", "convert_units"]
MAX_NATIVE_INPUT_BYTES = 256_000
MAX_NATIVE_OUTPUT_BYTES = 128_000


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: ToolName
    description: str
    argument: str
    argument_type: Literal["string", "number_array"]

    def input_schema(self) -> dict[str, object]:
        argument_schema: dict[str, object] = (
            {"type": "string"}
            if self.argument_type == "string"
            else {"type": "array", "items": {"type": "number"}}
        )
        return {
            "type": "object",
            "properties": {self.argument: argument_schema},
            "required": [self.argument],
            "additionalProperties": False,
        }


# A fixed, read-only allowlist. No descriptor is loaded from user input.
TOOLS = (
    ToolDefinition(
        "calculate",
        "Evaluate bounded real arithmetic (+, -, *, /, %, **, parentheses, "
        "sqrt, log, log10, exp, abs, sin, cos). Exponents must have magnitude "
        "at most 16. No Python code or external access.",
        "expression",
        "string",
    ),
    ToolDefinition(
        "describe_numbers",
        "Compute descriptive statistics for 1 to 100 finite real numbers, "
        "including mean, median, population variance and standard deviation.",
        "values",
        "number_array",
    ),
)


def is_tool_name(value: object, *, include_mcp: bool = False) -> TypeGuard[ToolName]:
    return isinstance(value, str) and (
        any(value == tool.name for tool in TOOLS)
        or (include_mcp and value == TOOL_NAME)
    )


def provider_tools(*, include_mcp: bool = False) -> list[dict[str, object]]:
    """Create fresh strict function schemas; the execution layer checks bounds."""
    result: list[dict[str, object]] = [
        {
            "type": "function",
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema(),
            "strict": True,
        }
        for tool in TOOLS
    ]
    if include_mcp:
        tool = descriptor()
        result.append(
            {
                "type": "function",
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["inputSchema"],
                "strict": True,
            }
        )
    return result


def tool_catalog(*, include_mcp: bool = False) -> list[dict[str, object]]:
    """Describe approved tools without granting invocation access."""
    result: list[dict[str, object]] = [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema(),
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        }
        for tool in TOOLS
    ]
    if include_mcp:
        result.append(descriptor())
    return result


@dataclass(frozen=True, slots=True)
class NativeFunctionCall:
    call_id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class NativeToolTurn:
    generation: GenerationResult
    function_call: NativeFunctionCall | None
    output_items: tuple[dict[str, object], ...]


class NativeToolModel(Protocol):
    @property
    def model_key(self) -> str: ...

    def complete_tool_turn(
        self,
        *,
        system_prompt: str,
        input_items: list[dict[str, object]],
        allow_tool: bool,
        include_mcp: bool = False,
    ) -> NativeToolTurn: ...
