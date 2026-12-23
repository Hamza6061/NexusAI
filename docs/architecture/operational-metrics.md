# Operational metrics

The private administrator dashboard at `/admin` includes process-local API
latency, HTTP outcomes, quota rejections, agent and tool activity, and routing
counts. Use an existing administrator account and the owner-authenticated
workspace. The dashboard refresh button retrieves a fresh snapshot from
`GET /api/v1/admin/metrics`; no paid model calls are made by that endpoint.

## Access and privacy

The endpoint requires the existing deployment authentication, administrator
role, active session and workspace binding. It is unavailable when the
administration feature is disabled. Responses are designated `Cache-Control:
no-store`. Administrators see deployment-wide aggregate counts, not a
per-account breakdown. No prompts, output text, documents, source URLs, tool
arguments, raw paths, query strings, account IDs, credentials or provider
identifiers are stored in the metrics collector. The fixed label sets prevent
untrusted input from creating arbitrary metric dimensions. The dashboard clears
its snapshot when its administrator session is invalidated.

## Interpretation

* `schema_version: 1`, `scope: "process"` and `uptime_seconds` identify the
  snapshot. Metrics are in memory, start at zero when the application is created,
  and reset upon restart. Multiple worker processes have independent counters.
  This is not a persistent monitoring service or a Prometheus exporter.
* HTTP groups include health, chat, chat streaming, vision, documents, search,
  document answers, document answer streaming and other versioned API requests.
  Static assets, metrics reads and admin/workspace context polling are excluded.
  Unknown versioned API paths map to a single other-API group.
* Status counts classify completed ASGI responses into status-code families;
  unfinished responses are counted as incomplete. HTTP 429 is additionally
  counted as rate limited. A streaming response can be HTTP 200 even if an
  application error occurs later; chat SSE application error events have a
  separate counter. Client disconnects need not produce an error event.
* Latency is elapsed server-side wall-clock time across the middleware call,
  including response generation and sending, for all recorded requests.
  It is not time to first token or browser end-to-end latency. The histogram
  uses fixed non-cumulative upper bounds in milliseconds, plus one overflow
  bucket. P95 is the upper bound of the bucket containing the nearest-rank 95th
  percentile, not an exact percentile; a null bound means no observations or
  that the percentile falls above the last bucket. The dashboard distinguishes
  these using the request count.
* Chat counters count returned application outcomes by effective mode and
  routing reason. Agent counters count result records, reported model calls
  and recognized tool attempts; tool counters separate completed and rejected
  steps. A completed application result can still fail delivery to a client.
  Failed or aborted calls that never produce a result are not included in
  agent trace aggregates.
* Operational counters do not replace the existing persistent usage ledger,
  quota enforcement, account audit records or server request tracing. Use the
  administrator usage overview for accounted cloud-call and cost estimates.
  These aggregates do not validate model answer quality or certify security.

## Validation

Run the unit and integration metrics tests without provider credentials; the
integration tests use a synthetic model transport. The tests exercise
authorization and workspace separation, quota rejection, completed/rejected tool
steps, a successful streaming result, an SSE error over HTTP 200, bounded
labels, concurrent updates, response interruption, and reset after restart
while persistent usage remains available.
