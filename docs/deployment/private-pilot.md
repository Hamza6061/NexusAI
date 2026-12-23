# Milestone 40A — Private hosting pilot

This is an owner-only deployment boundary, not a public multi-user service.
The document index is still shared within this deployment; do not distribute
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
