# Milestone 45: bounded computational agent

The workspace offers a separate **AI agent · computation** mode when cloud
intelligence is enabled. The existing chat endpoint accepts `mode: "agent"`.
It is covered by the same owner authentication, tenant binding, request limits,
conversation isolation and per-provider-call metering as ordinary chat.

## Action protocol and permission boundary

The cloud model selects one structured JSON action per call using the existing
tool-free completion interface. The server validates the action and dispatches
only one of two read-only local functions:

- `calculate`: bounded, finite real arithmetic and single-argument mathematical
  operations using an explicitly interpreted subset of Python's expression AST.
  No eval, compilation, shell, imports, arbitrary functions or attribute access.
- `describe_numbers`: count, sum, mean, median, minimum, maximum, population
  variance and population standard deviation for up to 100 finite real values.

Every request allows at most three tool attempts and four cloud completions.
Rejected tool arguments count toward the attempt limit. Invalid action schemas,
unknown tools and attempts beyond the budget terminate the request. All cloud
calls use the existing usage ledger; a quota denial stops the agent. No automatic
retries occur at the agent layer. The final answer is model-generated; the
independent, server-produced trace shows which calculations actually ran and
which were rejected. Floating-point arithmetic is approximate, not a
symbolic-math or financial-precision engine.

## Privacy and operating limits

By default only the current question and bounded tool records are supplied to
the model. [Opt-in agent conversation memory](agent-conversation-memory.md)
can additionally supply eligible same-mode turns. There is no implicit
conversation history, document retrieval, image attachment,
web search, shell execution, filesystem access, MCP connection or external
side effect. The mode itself is the user's opt-in to computation. If server
memory is enabled, the complete answer and trace are stored in that account's
conversation and never reused as eligible cloud conversation history. An
unsuccessful request does not append a completed conversation turn.

This is the original JSON-action framework. Milestone 46 adds a separate native
function-calling mode; see [Native tool agent](native-tool-agent.md). Neither
mode connects to external MCP servers. Do not register tools with external side effects
without an explicit authorization policy, argument schemas, confirmation,
resource limits and audit strategy. Agent outputs remain subject to model
errors; inferential claims are not guaranteed by successful tool execution.

## Verification

In the same private workspace, choose AI agent · computation and ask:
"Calculate the mean of 10, 20, 30 and 40, then increase it by 20%."

The expected results are mean 25 and increased value 30. Expand the agent
trace to inspect the server's completed tool steps, and check account usage for
the actual number of cloud calls. The agent may choose an equivalent sequence
of arithmetic/statistics actions rather than a prescribed sequence.

The tests use a simulated cloud transport for deterministic results, including
quota exhaustion mid-task, action-budget exhaustion and rejected arguments.
