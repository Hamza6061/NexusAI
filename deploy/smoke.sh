#!/usr/bin/env bash
# Run only against a private pilot; this deliberately restarts the app.
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose --env-file .env.deploy)
"${compose[@]}" config --quiet
app_id=$("${compose[@]}" ps -q app)
test -n "$app_id"
test "$(docker inspect --format '{{.HostConfig.ReadonlyRootfs}}' "$app_id")" = true
test "$(docker inspect --format '{{.Config.User}}' "$app_id")" = 10001:10001
test -z "$(docker port "$app_id")"
"${compose[@]}" exec -T app python deploy/container.py health
echo "PASS: private backend, non-root user, read-only root and authenticated health."

domain=$("${compose[@]}" exec -T proxy printenv NEXUSAI_DOMAIN)
ca=""
marker=""
cleanup() {
    if [ -n "$ca" ]; then rm -f "$ca"; fi
    if [ -n "$marker" ]; then
        "${compose[@]}" exec -T app python -c \
            'from pathlib import Path; import sys; Path(sys.argv[1]).unlink(missing_ok=True)' \
            "$marker" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

if [ "$domain" = localhost ]; then
    ca=$(mktemp)
    "${compose[@]}" exec -T proxy cat /data/caddy/pki/authorities/local/root.crt > "$ca"
    python deploy/container.py check-https "$domain" "$ca"
else
    python deploy/container.py check-https "$domain"
fi

marker=$("${compose[@]}" exec -T app python -c \
    'from tempfile import NamedTemporaryFile; f=NamedTemporaryFile(dir="/app/data",prefix=".container-smoke-",delete=False); f.write(b"nexusai-persistence"); f.close(); print(f.name)')
"${compose[@]}" restart app
"${compose[@]}" up -d --no-build --pull never --no-recreate --no-deps --wait --wait-timeout 180 app
"${compose[@]}" exec -T app python -c \
    'from pathlib import Path; import sys; p=Path(sys.argv[1]); assert p.read_bytes()==b"nexusai-persistence"; p.unlink()' \
    "$marker"
marker=""
"${compose[@]}" exec -T app python deploy/container.py health
echo "PASS: data persisted across restart; authenticated health restored."
echo "SUCCESS: private container smoke checks completed (no paid model calls)."
