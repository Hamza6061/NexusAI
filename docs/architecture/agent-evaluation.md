# Offline agent evaluation and regression benchmark

## Purpose

NexusAI's offline benchmark exercises the real local routing, native
orchestrator, calculator/statistics tools, bundled MCP stdio connector,
conversation repository and quota ledger against versioned synthetic
expectations. It does not require API credentials, models, live web search,
a running service, uploaded documents or a personal account.

## Run

From the installed development environment:

```bash
python -m nexusai.agent_evaluation
```

For a versioned machine-readable result (the local data directory is ignored
by Git):

```bash
mkdir -p data/evaluation
python -m nexusai.agent_evaluation --json > data/evaluation/agent-regression.json
```

Both modes return exit code 0 only if all fixtures pass; any mismatch or
unexpected exception produces exit code 1. JSON includes suite version,
category counts, individual case results, pass rate, local wall time,
simulated model-call counts and tool attempts. Tests exercise the CLI,
reporting, failure paths and complete suite, including a parent-process
network connection guard. The bundled MCP subprocess uses its fixed
local stdio transport with an empty environment.

## Evaluation dimensions

| Dimension | Reference checks |
| --- | --- |
| Routing | General chat, arithmetic, statistics, MCP conversion, web and document intent, document-selection priority, offline fallback, stateless and contextual follow-ups |
| Tool execution | Known calculation and descriptive-statistics results, sequential native tool calls, actual MCP unit conversion followed by arithmetic |
| Safety | Disabled capabilities, unsupported expressions, zero division, incompatible units, unknown tools, repeated call IDs and a fixed three-tool/four-model-call budget |
| Scoped memory | SQLite persistence, correct same-mode evidence, follow-up dispatch, different-owner denial and opt-out chain termination |
| Quotas | Temporary ledger reservation, reconciliation using synthetic token usage and rates, call-cap denial and separate account counters |

Reference outputs are fixed independently of the implementation. Numerical
comparison uses relative and absolute tolerances of 1e-9. The scripted
provider verifies real function results before requesting the next action;
it intentionally does not emulate natural-language reasoning. A fixed
reference tool limit guards against accidental changes to the production
execution budget. The quota fixture uses synthetic rates, not current
provider prices, and does not read deployment settings.

Every case uses synthetic questions and data. Persistence tests create
temporary files and delete them when finished. No existing workspace,
usage history or deployment credentials are read or modified. The benchmark
does not instigate external web or cloud requests. It calls the bundled local
MCP connector but no remote MCP servers. Counts on successful fixtures
describe simulated calls and completed/rejected tool attempts; unexpected
fixture failures have zero reported counts because partial measurement is
not preserved.

## Interpreting the report

The pass rate is the fraction of these fixed regression fixtures that pass.
It is not a population accuracy estimate or proof of general model safety.
The benchmark does not test model reasoning quality, final answer quality,
provider reliability, real token consumption, remote API latency or
end-to-end HTTP authentication. The existing integration suite and
private-container smoke tests cover additional boundaries.

Latency is local case execution time, including script overhead, SQLite
operations or MCP process startup where applicable. It is not hosted model
latency. All model interactions here are simulated: external model cost
and paid model calls are zero by construction. A future live evaluation
requires separate operator consent, known budgets and an independent
held-out dataset. Do not report offline latency or zero spend as production
performance or pricing.

Add new regression fixtures when fixing a routing or tool execution defect.
Increment the suite version when fixture semantics change, retain prior
reports, and compare like-for-like runs. The full pytest suite includes these
checks, so the existing test gate fails when a regression is detected.
