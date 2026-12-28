#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT/.venv/bin/python"

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "Usage: $0 APP_IMAGE PROXY_IMAGE [--strict]"
    exit 1
fi

APP_IMAGE="$1"
PROXY_IMAGE="$2"
MODE="${3:-}"

if [[ -n "$MODE" && "$MODE" != "--strict" ]]; then
    echo "Invalid security scan mode."
    exit 1
fi

EVIDENCE="$HOME/NexusAI-Security"
mkdir -p "$EVIDENCE"

if [[ -L "$EVIDENCE" || ! -O "$EVIDENCE" ]]; then
    echo "Unsafe security evidence directory."
    exit 1
fi

chmod 700 "$EVIDENCE"

REPORTS="$(mktemp -d "$EVIDENCE/scan.XXXXXX")"

echo "Security evidence: $REPORTS"

docker scout version > "$REPORTS/scanner-version.txt"

identity() {
    docker image inspect \
        --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$1"
}

APP_ID="$(identity "$APP_IMAGE")"
PROXY_ID="$(identity "$PROXY_IMAGE")"

{
    printf 'Scan started: %s\n' "$(date -u)"
    printf 'APP: %s %s\n' "$APP_IMAGE" "$APP_ID"
    printf 'PROXY: %s %s\n' "$PROXY_IMAGE" "$PROXY_ID"
} > "$REPORTS/image-identities.txt"

scan_image() {
    local name="$1"
    local image="$2"
    local expected="$3"

    [[ "$(identity "$image")" == "$expected" ]]

    echo "=== Scanning $name ==="

    docker scout sbom \
        --format spdx \
        --output "$REPORTS/$name.spdx.json" \
        "local://$image"

    docker scout cves \
        --format sarif \
        --output "$REPORTS/$name.sarif.json" \
        "local://$image"

    [[ -s "$REPORTS/$name.spdx.json" ]]
    [[ -s "$REPORTS/$name.sarif.json" ]]
    [[ "$(identity "$image")" == "$expected" ]]
}

scan_image app "$APP_IMAGE" "$APP_ID"
scan_image proxy "$PROXY_IMAGE" "$PROXY_ID"

[[ "$(identity "$APP_IMAGE")" == "$APP_ID" ]]
[[ "$(identity "$PROXY_IMAGE")" == "$PROXY_ID" ]]

if [[ "$MODE" == "--strict" ]]; then
    "$PYTHON" "$ROOT/deploy/security_gate.py" \
        --reports "$REPORTS" --strict
else
    "$PYTHON" "$ROOT/deploy/security_gate.py" \
        --reports "$REPORTS"
fi

echo "SUCCESS: Container security scan completed."
echo "Evidence stored in: $REPORTS"
