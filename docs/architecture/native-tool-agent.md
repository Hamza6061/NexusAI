# Milestone 46: native tool calling and tool catalog

The workspace keeps its original JSON-action **AI agent · computation** mode
and introduces the opt-in **AI agent · native tools** mode (`agent_native`).
Both execute the same fixed, read-only function registry. No new dependencies
or credentials are needed.

## Native protocol

The OpenAI Responses adapter advertises strict JSON function schemas, disables
parallel calls, and sends at most four metered requests per user operation.
Each of the first three requests may yield one function call. The final request
disallows further tool calls. The application validates the name, unique call
ID and bounded arguments, dispatches the approved local function, and sends a
function_call_output item identified by that call ID. Unknown calls, repeated
IDs, malformed JSON, unexpected protocol items and excess requests fail closed.
A rejected calculation consumes an attempt and may be corrected within budget.

With provider storage disabled, a request replays its own earlier output items
and encrypted reasoning payload (if returned), in order. This temporary
protocol state is bounded and never recorded in the conversation or trace.
By default only the current question and its tool loop are submitted.
[Opt-in agent conversation memory](agent-conversation-memory.md) can supply
prior same-mode agent records as data, never prior protocol state. Private
documents, web search and remote tools are not attached. The stable trace
contains only actual local arguments, status and results. The final answer
is still model-generated and may be inaccurate.

## Catalog and policy

`GET /api/v1/chat/tools` describes the local registry, budgets and availability.
It uses the same private request boundary as the existing chat capabilities
endpoint and returns no account data or secrets. Descriptors use the MCP-style
name, description, inputSchema and read-only annotation conventions. Annotations
are descriptive, not an authorization mechanism. This endpoint is NOT an MCP
server or client: it implements no MCP session, transport or invocation API.
Arbitrary external connectors, executable tools, files and shell commands
remain unavailable. Milestone 47 adds a separate opt-in mode for the bundled
read-only [MCP unit connector](mcp-unit-connector.md). The registry is static, with server-side validation.

Every native turn goes through the existing usage reservation and settlement
path. The reservation counts serialized input and function schemas;
conservatively metering encrypted protocol replay can raise reservations.
Only the exact built-in function definitions are accepted by the ledger, and
there is no web-search reserve for them. Model/token/budget failures do not
fall back to an additional provider call or persist an incomplete chat turn.

## Verification

Select AI agent · native tools. Ask: "Use your statistical and calculator tools
to calculate the mean of 10, 20, 30 and 40, then increase it by 20%."

The mean is 25 and final value 30. The model may choose equivalent local
calculations. Expand the tool trace, check usage and reload the conversation
to confirm the trace persists without private protocol internals. The existing
JSON-action mode should still work. The automated tests use an HTTP mock, not
a paid live provider; live compatibility must also be checked in the deployed
workspace.

References (protocol design):
- https://platform.openai.com/docs/guides/function-calling
- https://platform.openai.com/docs/guides/reasoning
- https://blog.modelcontextprotocol.io/posts/2026-03-16-tool-annotations/
