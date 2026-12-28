# Milestone 44 — Production Docker packaging (private pilot)

This packages the existing single-worker, owner-gated tenant deployment.
It is **not** public sign-up, horizontal scaling, or a security certification.
The cloud assistant, web research, saved research, vision and document RAG
use the existing cloud provider and local pinned CPU embeddings. Legacy
Ollama-only inference paths require a separately configured local model server;
this compose stack intentionally does not provide one.

## 1. Prerequisites

Use current Docker Desktop (Mac) or Docker Engine with Compose v2 (Linux).
The stack uses Linux CPU Python dependencies, a pinned MiniLM revision and
the hashes already checked into configs/embedding-model-lock.json. Build
requires access to the Python package and CPU PyTorch registries. The
prepared model is copied from the verified local NexusAI model cache;
no model downloads are attempted in production. Use a trusted builder
and allow several GB of RAM/disk for the Python/RAG image. The exact Linux
wheel set must be tested on the target CPU architecture.

From the repository root, in the existing virtual environment:

```bash
docker version
docker compose version
python deploy/container.py prepare-model
python deploy/container.py init-secrets
cp -n .env.deploy.example .env.deploy
```

The first command that prepares the model requires the existing pinned
MiniLM installation. If it is absent, provision it using the repository's
normal model setup on a trusted development machine; do not substitute
an unverified snapshot. The staged files under models/container-minilm
are ignored by Git. The image itself verifies every model file at build
and again at start; model inference remains offline.

The secret command creates a fresh random owner token and prompts for the
OpenAI API key without echo. It never replaces an existing secret. Secret
files reside in a 0700 host directory; individual files are mode 0444 so
the non-root service can read the bind-mounted files. On POSIX hosts, the
parent directory prevents other unprivileged users from traversing to the
files. Use a private host and trusted Docker administrators. Never put
credentials in Git, the image, .env.deploy, or build arguments. Do not
share the owner token. Both secrets are mounted only in the app service,
not Caddy. Compose file-backed secrets are not an encrypted secret vault.
The entrypoint reads them into the app's process environment because
existing NexusAI adapters use that interface.

## 2. Configure usage estimates and launch locally

Edit .env.deploy. Populate the three positive pricing estimates for your
selected provider model (see the provider's pricing dashboard):

- input rate: microUSD charged per million input tokens;
- output rate: microUSD charged per million output tokens;
- web rate: microUSD charged per search/tool call.

For example, a price of USD 1.25 per million tokens converts to 1250000,
and USD 0.01 per search converts to 10000. These are conversion examples,
**not quoted current prices**. Default monthly estimated budgets are $2
per account and $8 across this deployment. Allow enough reservation
budget for tested requests. Also configure provider-side cost controls.
See private-pilot.md for limitations of the usage ledger.

```bash
docker compose --env-file .env.deploy config --quiet
docker compose --env-file .env.deploy build
docker compose --env-file .env.deploy up -d --wait --wait-timeout 180
docker compose --env-file .env.deploy ps
```

Only Caddy ports 80/443 are published, loopback-only by default. The app
uses UID/GID 10001, a read-only root filesystem, a writable data volume,
a temporary filesystem and no Linux capabilities. The project bridge
allows outbound cloud traffic, but the app has no published port. Only
loopback (the authenticated local probe) and the explicitly assigned Caddy
proxy IP are trusted by Uvicorn for forwarded protocol headers. Do not
connect unrelated containers to the project bridge. If the subnet conflicts,
change the subnet and proxy IP together, retaining the exact trust boundary.

## 3. Test the local HTTPS endpoint

Caddy creates its own local certificate authority for localhost. Its
authority key and configuration stay in persistent named volumes. Docker
cannot automatically make your host browser trust the local CA.

```bash
docker compose --env-file .env.deploy exec -T proxy \
  cat /data/caddy/pki/authorities/local/root.crt > /tmp/nexusai-local-root.crt
curl --cacert /tmp/nexusai-local-root.crt -I https://localhost/health
```

An unauthenticated probe should return 401. The generated certificate is
specific to this deployment. For browser testing, temporarily trust **only
that verified local root certificate** in macOS Keychain Access or an
isolated browser profile, then navigate to https://localhost. Never bypass
TLS validation or trust an unrelated root. Remove local CA trust when the
pilot is retired. Do not distribute the CA private key.

When prompted by HTTP Basic authentication, use username nexus and the
owner token (retrieve the password only in a private terminal from
deploy/secrets/owner_token). Then create or sign in to a private account.
Test general conversation, automatic web research, uploads, saved research,
vision and streaming. These are live provider calls and may incur charges.

Run the automated non-billable acceptance smoke test before using real data:

```bash
bash deploy/smoke.sh
```

It checks container permissions, unexposed backend, valid HTTPS, owner
authentication, cross-origin rejection, forwarded-protocol spoof resistance,
account gate, HTTP redirect and persistent writable storage after restarting
the app. It writes and removes a temporary marker in the volume. It does not
prove tenant security or call the AI provider. If a certificate is still
being provisioned, wait and retry once the origin is healthy.

## 4. Host a private HTTPS pilot

**Deployment restriction:** External hosting is currently blocked pending remediation of critical/high vulnerabilities, strict container scanning and independent security review. The following instructions are retained for future approved deployments.

See [container security](container-security.md).


Deploy the same reviewed commit to a Linux VM, prepare the same verified
model (or transfer just the staged verified files via a trusted channel),
and create new deployment secrets on that host. Do not copy the development
data directory or API key into the image.

In the host's .env.deploy set NEXUSAI_DOMAIN to the actual bare DNS
hostname, for example nexus.hamzamuhammad.com **only if you intentionally
configure that DNS record**, and NEXUSAI_BIND_IP=0.0.0.0. Use an A record
pointing to the VM, and an AAAA record only if IPv6 actually works. Allow
public TCP 80/443 for certificate provisioning and HTTPS; do not open
8000. Caddy requests and renews the domain's public TLS certificate.
Keep the existing owner gate; do not advertise registration publicly.
Set budgets and monitoring before admitting trusted testers.

```bash
docker compose --env-file .env.deploy up -d --build --wait --wait-timeout 180
bash deploy/smoke.sh
```

Production checklist: use a dedicated service API key, verify provider-side
limits, review dependencies and Linux image vulnerability scans, pin
reviewed base and proxy image digests for release, verify the certificate
and proxy routes, and test the complete tenant/account workflow on the host.
The image tags and transitive Python dependencies are not fully locked
by digest; this milestone does not claim reproducible production releases.

## 5. Operations

```bash
docker compose --env-file .env.deploy ps
docker compose --env-file .env.deploy logs --tail 100 app proxy
docker compose --env-file .env.deploy restart app
docker compose --env-file .env.deploy down
```

Never run down -v or remove the data volumes unless intentionally deleting
all stored state. The named nexus_data volume contains the users, private
libraries, conversations, research, quota records and audit information.
The Caddy volumes hold TLS material. Back up the app volume while the app
is stopped (including DBs and indexes together), encrypt the backup, check
restore on a separate deployment before upgrades, and restrict access.
Follow the [private recovery runbook](backup-recovery.md) for the offline
backup and isolated verification commands. Do not share private logs or backups.

Use the existing offline admin CLI with the application stopped:

```bash
docker compose --env-file .env.deploy stop app
docker compose --env-file .env.deploy run --rm --no-deps app python -m nexusai.admin list
# If needed, run the documented promote/demote/delete command here.
docker compose --env-file .env.deploy up -d --wait --wait-timeout 180
```

For credential rotation, stop the app, prepare replacement credentials in
a private location with the documented parent/file permissions, then
replace the intended secret file. Recreate the application container with
up -d --force-recreate app (bind-mounted files may reference the previous
inode). Verify the new credential and revoke the old API key at the provider.
Never pass secret values on command lines or in shell history.

References:
- https://docs.docker.com/compose/how-tos/use-secrets/
- https://caddyserver.com/docs/automatic-https
- https://caddyserver.com/docs/caddyfile/directives/reverse_proxy
- https://www.uvicorn.org/settings/
