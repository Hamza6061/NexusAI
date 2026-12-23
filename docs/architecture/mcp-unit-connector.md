# Milestone 47: bounded MCP connector

The optional **AI agent · MCP tools** mode (API mode `agent_mcp`) extends
native function calling with a separately running, bundled MCP server. The
existing JSON-action and native computation modes remain unchanged. There are
no new package dependencies.

## Registration and authorization

The operator must explicitly enable `NEXUSAI_MCP_ENABLED=true`. It defaults
to false, including in Docker Compose. A separate chat mode is the user's
opt-in to that connector. The existing authenticated tenant boundary and usage
limits apply. The private tool catalog describes the allowlisted connector
when enabled; reading the catalog does not launch a subprocess.

There is exactly one approved connector, `nexusai-unit-converter`, with one
read-only tool, `convert_units`. Its three arguments are a finite nonnegative
value (at most 10^12), a source unit, and a compatible target unit. The supported
units are m/km/mi, g/kg/lb, and s/min/h. The schema and connector name are
pinned in the application. Untrusted tool descriptions, additional tools,
changed schemas and paginated discovery results are rejected.

The original JSON and native modes continue to advertise only their two local
tools. The MCP mode advertises those two tools plus the approved converter.
No user, account, or model can register another server, choose a command or
URL, supply environment variables, or invoke arbitrary tools. The only process
launch is the packaged Python interpreter and exact companion script, with
isolated Python startup and an empty child environment. It receives only the
validated conversion arguments, not API keys, history, private documents, or
the user's full prompt. The process is not a general-purpose OS sandbox; it
runs under the application's existing OS account and container controls. Never
substitute an unreviewed server or give it arbitrary filesystem/network access.

## Transport and execution

For compatibility with the separately launched MCP service, the connector pins
the MCP 2025-11-25 stdio lifecycle. Each tool attempt establishes a fresh
newline-delimited JSON-RPC session, initializes it, acknowledges initialization,
discovers the server's tools and verifies exact local policy before calling
the requested tool. The client accepts one response per matching request ID.
It ignores untrusted result text and accepts only the expected structured
conversion result with finite numeric values and matching units. Frame size is
bounded at 16 KiB, the session has a five-second total protocol deadline, and
the child is reaped on success and failure. Invalid arguments are rejected
before starting the process.

This is an intentionally narrow MCP client and companion server, not a general
MCP host. The newer sessionless MCP 2026-07-28 lifecycle, arbitrary third-party
servers, HTTP transports, resources, prompts, sampling, and OAuth registration
are out of scope. The catalog remains an ordinary authenticated REST API.

The original agent limit (three tool attempts and four model calls) remains
unchanged. Every model call is reserved and settled by the same durable usage
ledger, which accepts the extended exact schema only when the connector is
enabled. The tool itself runs locally without a separate paid service.
Connector failures stop the operation without fallback or completed-turn
persistence. The final answer remains model-generated; the visible trace
records only successful/rejected tool calls and their results.

## Local operator verification

With Docker rebuilt, set NEXUSAI_MCP_ENABLED=true in the existing private
deployment environment file. Recreate only the app service. No port, API key
or paid subscription is added. To disable the connector, set the flag false
and recreate the app.

Choose **AI agent · MCP tools** and ask:
"Use the MCP unit conversion tool to convert 5 km to metres, then use the
calculator to increase the converted value by 20%."

Expected: a completed MCP convert_units step yielding 5000 m, followed by a
calculator step yielding 6000 m, and a final answer. Model tool selection can
vary. Expand the trace and inspect usage.

Automated tests exercise a real child process and stdio discovery/call,
schema rejection, timeout cleanup, mode separation, request/account
authorization, quota exhaustion and persistence. The provider responses in
these tests are mocked; live provider compatibility must be tested separately.

Official protocol references:
- https://modelcontextprotocol.io/specification/2025-11-25/server/tools
- https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
- https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
