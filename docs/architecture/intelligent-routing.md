# Intelligent routing (Milestone 48)

Intelligent routing is an optional mode of the existing assistant. A deterministic
local intent classifier selects an existing capability before model generation
and provider-call metering. It never calls a classification model,
loads documents, or sends conversation text to a router. With explicit agent
memory consent, the immediately preceding eligible agent mode can guide a
referential follow-up. See [agent conversation memory](agent-conversation-memory.md).

## Routing policy

| Priority | Intent | Resolved mode |
| --- | --- | --- |
| 1 | Selected document or document/page reference | My documents |
| 2 | Explicit MCP or native calculator request (if enabled) | MCP or native agent |
| 3 | Explicit public search or latest/recent news request (if enabled) | Web research |
| 4 | Recognised unit conversion (MCP enabled) | MCP agent |
| 5 | Opted-in native/MCP agent follow-up | Previous eligible agent mode |
| 6 | Recognised numerical calculation (cloud enabled) | Native agent |
| 7 | Other/ambiguous questions | General conversation |

The route is resolved once. Explicit unavailable tools or search return the existing
capability error instead of silently pretending to have used them. Other numerical
requests may fall back to general conversation when tools are disabled. Simple
negative instructions such as "without tools" or "do not search the web" suppress
those routes. This is a bounded heuristic, **not a privacy classifier or a complete
natural-language policy engine**; use explicit modes for sensitive workflows.

Document scope takes precedence. Smart mode never automatically combines private
documents and public web search, performs deep research, searches saved research,
or accesses images; these remain explicit modes. It never passes browser-provided
previous-question hints. Existing account boundaries, quota accounting and tool
limits still apply. Web history is filtered by the existing web-only policy;
general requests may reuse eligible general and web turns; agents receive no
prior conversation history unless agent memory is explicitly enabled. General
or document answers may use the configured model provider; users must not assume that local classification implies all
answer generation is local.

## Contract

POST /api/v1/chat or /api/v1/chat/stream with `mode: "smart"`. The response
contains the resolved `mode` and a `routing` object with the chosen mode and a
stable reason code. Its metadata persists with server-side conversation turns.
Explicit modes retain their behavior. Smart mode uses the normal complete-result
path (not incremental cloud text); the SSE endpoint provides processing,
heartbeat and result events. No additional provider request is introduced by
classification. Combined and deep research flags cannot be passed in smart mode.

In the workspace, choose **Intelligent routing**. A selected document constrains
the route. The answer displays the routing decision, separate from tool traces.
