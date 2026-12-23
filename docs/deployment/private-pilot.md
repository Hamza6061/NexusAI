# Milestone 40A — Private hosting pilot

This is an owner-only deployment boundary, not a public multi-user service.
Unless the optional tenant workspace mode below is enabled, the document index is shared within this deployment; do not distribute
the owner credential to other users. Browser capability keys partition chat
and research memory but are not an account/tenant authentication system.

## Required configuration

- Use a separate persistent data directory for the pilot, with restrictive
  filesystem permissions, backups and a documented deletion policy.
- Set `NEXUSAI_ENVIRONMENT=production`, `NEXUSAI_DEBUG=false` and
  `NEXUSAI_DEPLOYMENT_ORIGIN` to your canonical HTTPS origin, without a path.
- Generate 32 random bytes encoded as a URL-safe token:
  `python -c 'import secrets; print(secrets.token_urlsafe(32))'`.
  Store it in your host's secret manager as `NEXUSAI_DEPLOYMENT_TOKEN`;
  never commit it, include it in a URL or send it to the model.
- Set `OPENAI_API_KEY` separately and configure the provider's own budgets.
- Place the application behind a trusted HTTPS reverse proxy. Restrict the
  application listener to loopback; never expose it directly. Redirect plain
  HTTP to HTTPS at the proxy. The proxy must preserve the canonical Host,
  overwrite forwarded-protocol headers, reject ambiguous request framing and
  enforce body/header/time limits. Do not log Authorization or request bodies.
- Use exactly one application worker and one replica. For a proxy running
  on the same host, the (private, loopback-only) application command is:

  ```bash
  python -m uvicorn nexusai.api.main:create_app --factory \
    --host 127.0.0.1 --port 8000 --workers 1 \
    --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-access-log
  ```

  If the proxy is not on the same host, redesign this network boundary and
  explicitly configure its trusted address rather than trusting all clients.

## Access and acceptance

Open the canonical HTTPS address directly in the browser (cross-site
requests are refused). Sign in at the HTTP Basic prompt with username
`nexus` and the deployment token as password. No credentials are stored in
JavaScript. The browser may cache Basic credentials; close its private
session when finished. Rotate the token by updating the secret and restarting
the service. All production HTTP routes, including health, static files,
legacy document endpoints and streaming, require authentication. Swagger,
ReDoc and the schema endpoint are disabled in production. Mutations require
the canonical Origin header even from scripts. Health checks must use the
configured HTTPS host and authenticated credentials.

Defaults: 12 admitted mutations per rolling minute, 150 per rolling 24 hours
and 2 concurrent admitted mutations. These controls are in-memory per worker,
reset on restart, and are not a billing limit. A cancelled HTTP response
does not guarantee cancellation of work already accepted by a cloud provider.
Use separate cloud usage alerts, budget controls and proxy-level limits.
Request bodies have endpoint-specific caps and a 30-second body-read timeout.
No production request reaches the router without the owner gate.

Check unauthenticated access (401), incorrect origin (403), normal chat,
stream cancellation, document upload, memory and research, rate limiting
(429), and persistence after restart. Use test data first. Verify the actual
TLS/proxy configuration before any hosted pilot.

## Remaining release gates

Public sign-up is deliberately disabled: tenant-scoped uploads, retrieval,
conversations, research, authorization, durable quotas, account lifecycle,
abuse controls, security review and hosted end-to-end testing are required
before opening registration. This pilot is not a security certification.

## Optional private account pilot (40B)

With the production HTTPS owner gate already configured, opt in with
`NEXUSAI_PRIVATE_ACCOUNTS_ENABLED=true`. Use the Private account link in the workspace, or navigate directly to
`/accounts` after authenticating with the existing owner credential. Development and
testing configurations do not expose the account page or endpoints, even if
the switch is enabled. This is not a public sign-up feature.

The account page supports registration, login, session inspection and logout.
Email identifiers are case-insensitive, supported as ASCII identifiers only;
they are **not verified** and there are no email messages, password-reset
flows or OAuth integration yet. Use synthetic identities during the pilot.

Passwords use randomly salted scrypt (N=2^17, r=8, p=1), requiring 15–128
characters and preserving exact input. Only the encoded password hash is stored.
Each successful login rotates a random session token; only its SHA-256 digest
is persisted. The browser receives a host-only, Secure, HttpOnly, SameSite=Strict
session cookie. Server-side lifetime is eight hours, and logout revokes the
current token. There is one active session per account. Registration has a
private capacity limit of 100 accounts; the existing owner request budget
also covers registration, login and logout. Password hashing requires roughly
128 MiB of memory per operation, so size the deployment accordingly.

Accounts and account session digests are stored separately in
`<data_dir>/accounts/accounts.sqlite3`. Keep that directory private and
persist it with your other private data. Backups contain sensitive hashes and
must be protected as production secrets.

**In the 40B account-only mode, account cookies do not isolate shared resources.** The original owner gate
still applies to every route, including account operations. Do not disclose
the owner credential or invite public users. Signing out of the test account
does not clear HTTP Basic owner access. Before a public release, implement
tenant-scoped authorisation and storage, account recovery, email verification,
durable login abuse controls, credential lifecycle management and review.


## Optional isolated account workspaces (41)

Enable only for the private pilot:

```dotenv
NEXUSAI_ENVIRONMENT=production
NEXUSAI_PRIVATE_ACCOUNTS_ENABLED=true
NEXUSAI_TENANT_WORKSPACES_ENABLED=true
```

The owner credential and HTTPS gate remain mandatory. A valid, unexpired account
session is additionally required for workspace and intelligence routes.
Sign in at `/accounts`, then open the workspace. Each account has its own
SQLite knowledge, conversations and research databases under
`<data_dir>/tenants/<account_id>/database/`. The account id is established
by the server from the session, never from an arbitrary request header.
The shared embedding model does not hold tenant-specific retrieval indexes.
Repositories are constructed per request, so large libraries may incur extra
index-rebuild latency; measure before expanding the private pilot.

Existing shared data and browser capability keys are **not migrated or imported**.
Back up the data directory before opting in. New workspaces start empty.
Do not toggle back to shared mode while users are accessing the service.
Keep the entire data directory private; OS-level access and backups are outside
this application isolation boundary.

The browser persists successful text conversations on the account's server
instead of using shared origin local storage. Image turns are not persisted.
Explicitly saved research and uploaded documents are account-specific.
A fresh workspace context binds requests to the signed-in account, preventing
stale tabs from silently switching accounts. Logout revokes the session; tabs
close their workspaces when notified or when revalidation detects a change.
Already delivered data or in-flight requests cannot be retroactively revoked.

API clients first authenticate through the owner gate, sign into the account,
and use its session cookie. Read `GET /api/v1/workspace/context`; attach the
returned `account_id` as `X-NexusAI-Workspace` to subsequent protected API
requests. It is a non-secret request binding, not an authentication token.
An absent or mismatched binding receives 409; an absent or expired session
receives 401. Browser capabilities cannot override session ownership.

Before enabling public access, complete durable per-account request/token/cost
quotas, account recovery, email verification, abuse testing and TLS-hosted
security review. The private pilot is still single-worker, owner-gated, and
not suitable for public registration.

## Optional durable usage controls (42)

After configuring the isolated private account workspace (41), enable:

```dotenv
NEXUSAI_USAGE_LIMITS_ENABLED=true
```

When cloud inference is enabled, also configure positive
`NEXUSAI_USAGE_INPUT_RATE_MICROUSD`, `NEXUSAI_USAGE_OUTPUT_RATE_MICROUSD`,
and `NEXUSAI_USAGE_WEB_RATE_MICROUSD` values before starting the service.
Use conservative rates for your selected model and update them when its
pricing changes. Obtain them from the provider's current pricing page.
Input and output rates are millionths of a US dollar **per million tokens**;
for example, a hypothetical $2 per million tokens is 2000000, while a
hypothetical $0.01 per search call is 10000. These examples are unit
conversions, not actual model prices.

The defaults, all configurable in the environment template, are:

| Account allowance | Daily | Monthly |
| --- | ---: | ---: |
| Admitted heavy operations | 50 | 500 |
| Deep-research requests (also a heavy operation) | 3 | 30 |
| Cloud-call attempts | 100 | 500 |
| Accounted cloud tokens | 1,000,000 | 10,000,000 |
| Estimated spend | — | USD 2 |

The default deployment-wide monthly estimated budget is USD 8, shared by
all accounts using this database. Existing owner-gate limits still apply.
Calendar days and months use UTC, not browser-local time. Uploads, searches,
document asks, chat, streaming chat and vision count as heavy operations.
Admitted requests count even on failure. Every paid cloud attempt reserves
tokens and estimated cost transactionally **before** dispatch, including
individual calls during deep research. The reservation includes a configurable
minimum input allowance (default 65,536 tokens), text input size, bounded
output and any permitted search calls. On a completed response with valid usage,
the ledger reconciles to observed tokens and search calls using the rates at
admission. Failed, cancelled, interrupted or unconfirmed calls retain their
reservation. Late settlement stays in the original admission period.

Admission is transactional across accounts and survives restart. The ledger is
stored independently of private knowledge in
`<data_dir>/usage/usage.sqlite3`; keep it private and persistent. It contains
account IDs, time-period counters and estimates, not prompts, uploaded content
or provider keys. Clearing chat or research does not reset usage. Back up the
ledger consistently with the rest of the data directory. Do not delete it to
reset usage and do not run separate deployments with separate ledgers expecting
one shared budget.

The workspace sidebar and authenticated `GET /api/v1/usage` show the current
account's allowances and estimates, including reservations without confirmed
usage. The API requires the same authenticated session and workspace binding
as other tenant routes and does not reveal other accounts' usage. HTTP 429
(or an SSE error after streaming headers) signifies an exhausted allowance;
storage errors fail closed with 503 or a streaming error. Disabling the
feature restores the prior behavior; development/shared mode never uses it.

**These are admission controls and conservative estimates, not a guaranteed
provider billing cap.** Provider tokenization, image and search content
charges, discounts, retries outside this adapter, pricing changes, delayed
usage and taxes can differ from this estimate. A completed call can report
more usage than reserved; subsequent calls are then blocked if over budget.
No additional search is triggered merely to account for usage. Maintain
provider-side spending controls and alerts and review actual invoices. Keep
public registration disabled and verify quotas, TLS, persistence and isolation
on the actual host before expanding access.
