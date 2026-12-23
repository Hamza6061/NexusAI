"""Prepare verified model inputs, secret files and private container probes."""

import base64
import getpass
import http.client
import json
import os
import re
import secrets
import shutil
import ssl
import sys
import tempfile
from hashlib import file_digest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "configs" / "embedding-model-lock.json"
SECRET_DIR = ROOT / "deploy" / "secrets"
MOUNTED_SECRETS = Path("/run/secrets")
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_PATH = Path.home() / ".cache/nexusai/models/all-MiniLM-L6-v2" / REVISION
STAGED_MODEL = ROOT / "models" / "container-minilm"
OWNER_PATTERN = re.compile(r"[A-Za-z0-9_-]{43,128}")


def verify_model(directory: Path, lock_path: Path = LOCK) -> None:
    """Verify every pinned file; do not load executable model code."""
    manifest = json.loads(lock_path.read_text(encoding="utf-8"))
    if manifest["revision"] != REVISION:
        raise ValueError("Unexpected embedding model revision.")
    for name, expected in manifest["files"].items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid model manifest path.")
        path = directory / relative
        if path.stat().st_size != expected["size_bytes"]:
            raise ValueError(f"Incorrect model size: {name}")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected["sha256"]:
                raise ValueError(f"Incorrect model fingerprint: {name}")


def stage_model(
    source: Path = MODEL_PATH, target: Path = STAGED_MODEL, lock_path: Path = LOCK
) -> None:
    """Copy only verified model files; never copy the whole host cache."""
    verify_model(source, lock_path)
    if target.exists():
        verify_model(target, lock_path)
        print("Verified staged model already exists.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    files = json.loads(lock_path.read_text(encoding="utf-8"))["files"]
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        staged = Path(temporary) / "model"
        staged.mkdir(mode=0o755)
        staged.chmod(0o755)
        for name in files:
            destination = staged / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.parent.chmod(0o755)
            shutil.copyfile(source / name, destination)
            destination.chmod(0o644)
        verify_model(staged, lock_path)
        staged.rename(target)
    print("Verified embedding model staged for the build.")


def protect_secret_directory(directory: Path) -> None:
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid():
        raise ValueError("Secret directory must be owned by the current user.")
    directory.chmod(0o700)


def write_secret(name: str, value: str, directory: Path = SECRET_DIR) -> None:
    """A 0700 parent protects 0444 files readable by the non-root container."""
    protect_secret_directory(directory)
    path = directory / name
    # Exclusive creation: never overwrite existing credentials or symlinks.
    with path.open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o400)
        stream.write(value)
        stream.flush()
        os.fchmod(stream.fileno(), 0o444)


def init_secrets() -> None:
    protect_secret_directory(SECRET_DIR)
    if not (SECRET_DIR / "owner_token").exists():
        write_secret("owner_token", secrets.token_urlsafe(32))
    if not (SECRET_DIR / "openai_key").exists():
        key = getpass.getpass("OpenAI API key (hidden): ").strip()
        if not key or any(char.isspace() for char in key):
            raise ValueError("A nonempty API key is required.")
        write_secret("openai_key", key)
    read_credentials(SECRET_DIR)
    print("Secret files are ready. Existing credentials were not changed.")


def read_credentials(directory: Path = MOUNTED_SECRETS) -> tuple[str, str]:
    token = (directory / "owner_token").read_text(encoding="utf-8").strip()
    key = (directory / "openai_key").read_text(encoding="utf-8").strip()
    if (
        not OWNER_PATTERN.fullmatch(token)
        or not key
        or any(char.isspace() for char in key)
    ):
        raise ValueError("Missing or invalid deployment credentials.")
    return token, key


def authorization(token: str) -> str:
    return "Basic " + base64.b64encode(f"nexus:{token}".encode()).decode("ascii")


def health() -> None:
    """Use loopback only, authenticated and with the trusted proxy scheme."""
    token, _ = read_credentials()
    authority = urlsplit(os.environ["NEXUSAI_DEPLOYMENT_ORIGIN"]).netloc
    connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=3)
    try:
        connection.request(
            "GET",
            "/health",
            headers={
                "Host": authority,
                "X-Forwarded-Proto": "https",
                "Authorization": authorization(token),
            },
        )
        response = connection.getresponse()
        if response.status != 200 or json.loads(response.read())["status"] != "ok":
            raise ValueError("Authenticated liveness probe did not pass.")
    finally:
        connection.close()


def check_https(domain: str, ca_file: str | None = None) -> None:
    """Probe public proxy without following redirects or printing credentials."""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.\-]*[a-z0-9])?", domain):
        raise ValueError("Specify the bare canonical hostname.")
    token, _ = read_credentials(SECRET_DIR)
    context = ssl.create_default_context(cafile=ca_file)

    def request(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        connection = http.client.HTTPSConnection(
            domain, 443, context=context, timeout=15
        )
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    auth = {"Authorization": authorization(token)}
    checks = (
        ("/health", {}, 401),
        ("/health", auth | {"Origin": "https://untrusted.invalid"}, 403),
        ("/health", auth | {"X-Forwarded-Proto": "http"}, 200),
        ("/api/v1/documents", auth, 401),
    )
    for path, headers, expected in checks:
        status, body = request(path, headers)
        if status != expected:
            raise ValueError(f"HTTPS check {path}: expected {expected}, got {status}.")
        if expected == 200 and json.loads(body)["status"] != "ok":
            raise ValueError("Unexpected health response.")
        print(f"PASS: {path} returned {expected}")
    connection = http.client.HTTPConnection(domain, 80, timeout=10)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        if (
            response.status not in {301, 308}
            or response.getheader("Location") != f"https://{domain}/health"
        ):
            raise ValueError("HTTP was not redirected to the canonical HTTPS origin.")
        print("PASS: HTTP redirects to HTTPS without sending credentials.")
    finally:
        connection.close()


def run(command: list[str]) -> None:
    """Fail closed on invalid environment or model before exec'ing the command."""
    if not command:
        raise ValueError("No container command supplied.")
    if os.getuid() != 10001:
        raise ValueError("Container must run as UID 10001.")
    token, key = read_credentials()
    os.environ["NEXUSAI_DEPLOYMENT_TOKEN"] = token
    os.environ["OPENAI_API_KEY"] = key
    verify_model(MODEL_PATH)
    from nexusai.core.config import Settings

    config = Settings()
    if not (
        config.environment == "production"
        and not config.debug
        and config.deployment_origin
        and config.private_accounts_enabled
        and config.tenant_workspaces_enabled
        and config.usage_limits_enabled
        and config.administration_enabled
        and config.cloud_enabled
        and config.web_search_enabled
    ):
        raise ValueError("Required private pilot controls are not enabled.")
    os.execvp(command[0], command)


def main() -> None:
    if len(sys.argv) < 2:
        raise ValueError("No container operation specified.")
    command, *args = sys.argv[1:]
    if command == "prepare-model" and not args:
        stage_model()
    elif command == "verify-model" and not args:
        verify_model(MODEL_PATH)
    elif command == "init-secrets" and not args:
        init_secrets()
    elif command == "health" and not args:
        health()
    elif command == "check-https" and len(args) in {1, 2}:
        check_https(*args)
    elif command == "run":
        run(args)
    else:
        raise ValueError("Unknown container operation.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Do not accidentally include cloud or deployment secrets in an error.
        print(
            "NexusAI container operation failed. Check model, secret files, "
            "configuration and connectivity.",
            file=sys.stderr,
        )
        sys.exit(1)
