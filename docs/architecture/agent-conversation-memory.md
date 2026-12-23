# Opt-in agent conversation memory (Milestone 49)

## User workflow

1. Use an authenticated account, or enable local server conversation memory.
2. Choose Intelligent routing or one of the three computational agent modes.
3. Check **Use agent memory** before the first question and leave it checked
   for follow-ups. A new conversation, selecting another conversation, or
   refreshing the page requires opting in again.
4. Ask a calculation, then refer to its result in a follow-up. The answer
   shows how many earlier agent turns and completed tool results were included.

Agent memory is off by default. Like other cloud modes, the question and any
eligible context go to the configured cloud model, potentially increasing
metered input tokens. Do not include confidential data. The memory option does
not authorize new tools or external actions.

## Storage and context selection

The request field `agent_memory: true` requires an owned `conversation_id`
and an explicit agent or smart mode. An opted-in completed agent response
contains `agent_memory: {"prior_turns": 0, "prior_tool_results": 0}` on the
first turn, with actual counts on subsequent turns. This server-written
metadata marks that turn as eligible for future agent memory. Existing SQLite
conversation isolation, transactional revision checks, deletion and limits
apply; there is no database migration. Older turns without this marker are
not eligible. The browser never submits previous tool results or history.

Context is the contiguous most recent suffix of at most four eligible turns
of the **same resolved agent mode**, in chronological order. A completed
non-agent, opted-out, or different-mode turn cuts the chain. A failed request
does not add a completed turn. An account can delete a conversation to remove
its server-side agent memory. Opting out stops reuse on that request; it is
not retroactive deletion.

The ASCII JSON serialization of prior records is limited to 16,000 bytes.
Questions and answers are capped at 1,000 and 1,500 characters per prior turn;
tool records are kept intact, at most three completed local steps per turn.
Rejected structured tool records, document citations, web results, and cloud
general/web history are excluded. Prior question/answer text may still contain
user-provided content or discussion of rejected actions. A turn that would exceed the byte budget,
and all earlier turns, are omitted rather than cutting tool-result JSON.
General and web context selection never includes agent turns.

## Routing and execution

The normal route decision and capability gates still take precedence:
selected documents, document intent, explicit tools/public search and new
recognised unit conversions are handled by their existing routes. For
opted-in smart requests with an immediately preceding eligible native/MCP
agent turn, narrow referential phrases (e.g. "increase that result by 15%")
can continue the previous agent mode. Explicit mode changes are respected;
the original JSON-action agent is continued only by selecting that mode.
An unavailable prior capability fails closed. Routing remains deterministic
and performs no paid classification request. It is not general semantic
memory or a complete natural-language privacy classifier.

The prior records are JSON data in the current model request, not executable
provider conversation state. Opaque reasoning, function call IDs and past
function output protocol items are not replayed across requests. The system
prompt instructs the model to treat old content as data, distinguish prior
results from new executions and ask for clarification when necessary.
Only new tool actions count toward the existing three-attempt/four-call budget;
the provider adapter meters every new call. There is no vector search, extra
provider summarization, background job, or additional paid classification.

Smart and explicit agent requests use complete-result responses (SSE supports
processing and result events, not incremental agent text). The visible trace
lists current executions, separately from the historical context counts.
The model may misunderstand references or produce an incorrect answer despite
successful tools; users can explicitly select a mode or restate the question.
