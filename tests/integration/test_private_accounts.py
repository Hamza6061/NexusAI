"""Private account routes exercise real password hashing and SQLite."""

from pathlib import Path
from typing import NoReturn

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api.main import create_app
from nexusai.api.routes import accounts
from nexusai.core.config import Settings
from nexusai.infrastructure.repositories.account_store import SESSION_SECONDS

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
PREFIX = "/api/v1/accounts"
PASSWORD = "my test password for NexusAI"
CREDENTIALS = {"email": "Pilot@Example.com", "password": PASSWORD}
HEADERS = {"Origin": ORIGIN}


def unavailable_engine() -> NoReturn:
    raise AssertionError("Account requests must not initialise the AI engine.")


def pilot(tmp_path: Path, *, enabled=True, environment="production") -> TestClient:
    app = create_app(
        Settings(
            environment=environment,
            data_dir=tmp_path,
            private_accounts_enabled=enabled,
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
        ),
        rag_factory=unavailable_engine,
    )
    return TestClient(app, base_url=ORIGIN)


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [("development", True), ("testing", True), ("production", False)],
)
def test_accounts_not_exposed_by_default(tmp_path, environment, enabled):
    with pilot(tmp_path, enabled=enabled, environment=environment) as client:
        assert client.get("/accounts", auth=AUTH).status_code == 404
        response = client.post(
            PREFIX + "/register", auth=AUTH, headers=HEADERS, json=CREDENTIALS
        )
        assert response.status_code == 404
    assert not (tmp_path / "accounts").exists()


def test_account_routes_require_private_owner(tmp_path):
    with pilot(tmp_path) as client:
        for path in ("/accounts", "/accounts.css", "/accounts.js", PREFIX + "/me"):
            assert client.get(path).status_code == 401
        for path in ("/register", "/login", "/logout"):
            assert (
                client.post(
                    PREFIX + path, headers=HEADERS, json=CREDENTIALS
                ).status_code
                == 401
            )
        assert (
            client.post(PREFIX + "/register", auth=AUTH, json=CREDENTIALS).status_code
            == 403
        )
        assert client.get("http://nexus.example/accounts", auth=AUTH).status_code == 403
        assert not (tmp_path / "accounts").exists()

        page = client.get("/accounts", auth=AUTH)
        assert page.status_code == 200
        assert "Private pilot" in page.text
        assert client.get("/api/v1/chat/capabilities", auth=AUTH).json()[
            "private_accounts"
        ]
        assert 'id="account-link"' in client.get("/", auth=AUTH).text
        assert "form-action 'self'" in page.headers["content-security-policy"]
        assert client.get("/accounts.js", auth=AUTH).status_code == 200
        assert client.get("/accounts.css", auth=AUTH).status_code == 200


def test_private_account_lifecycle(tmp_path, monkeypatch):
    now = 1000
    monkeypatch.setattr(accounts, "time", lambda: now)
    with pilot(tmp_path) as client:
        client.auth = AUTH
        assert client.get(PREFIX + "/me").status_code == 401

        register = client.post(PREFIX + "/register", headers=HEADERS, json=CREDENTIALS)
        assert register.status_code == 201, register.text
        identity = register.json()
        assert identity["email"] == "pilot@example.com"
        assert set(identity) == {"id", "email", "created_at"}
        assert "set-cookie" not in register.headers
        assert PASSWORD not in register.text

        duplicate = client.post(PREFIX + "/register", headers=HEADERS, json=CREDENTIALS)
        assert duplicate.status_code == 409

        wrong = client.post(
            PREFIX + "/login",
            headers=HEADERS,
            json={**CREDENTIALS, "password": "wrong password long enough"},
        )
        unknown = client.post(
            PREFIX + "/login",
            headers=HEADERS,
            json={**CREDENTIALS, "email": "unknown@example.com"},
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()
        assert "set-cookie" not in wrong.headers
        assert "www-authenticate" not in wrong.headers

        response = client.post(PREFIX + "/login", headers=HEADERS, json=CREDENTIALS)
        assert response.status_code == 200
        assert response.json() == identity
        cookie = response.headers["set-cookie"]
        for attribute in ("httponly", "secure", "samesite=strict", "path=/"):
            assert attribute in cookie.lower()
        assert "domain=" not in cookie.lower()
        assert response.headers["cache-control"] == "no-store"
        token = client.cookies.get(accounts.COOKIE_NAME)
        assert token and token not in response.text
        database = (tmp_path / "accounts" / "accounts.sqlite3").read_bytes()
        assert PASSWORD.encode() not in database
        assert token.encode() not in database
        assert client.get(PREFIX + "/me").json() == identity

        # Account cookies cannot authenticate any owner-protected route by themselves.
        with pilot(tmp_path) as outsider:
            outsider.cookies.set(accounts.COOKIE_NAME, token, domain="nexus.example")
            assert outsider.get("/health").status_code == 401
            assert outsider.get(PREFIX + "/me").status_code == 401
            # With owner credentials, rotation makes the prior cookie unusable.
            response = client.post(PREFIX + "/login", headers=HEADERS, json=CREDENTIALS)
            assert response.status_code == 200
            assert client.cookies.get(accounts.COOKIE_NAME) != token
            assert outsider.get(PREFIX + "/me", auth=AUTH).status_code == 401

        now += SESSION_SECONDS
        assert client.get(PREFIX + "/me").status_code == 401
        response = client.post(PREFIX + "/login", headers=HEADERS, json=CREDENTIALS)
        assert response.status_code == 200
        active = client.cookies.get(accounts.COOKIE_NAME)
        assert active
        assert client.post(PREFIX + "/logout", headers=HEADERS).status_code == 204
        assert client.get(PREFIX + "/me").status_code == 401
        # Replay the revoked token with valid owner authentication.
        assert (
            client.get(
                PREFIX + "/me", headers={"Cookie": f"{accounts.COOKIE_NAME}={active}"}
            ).status_code
            == 401
        )
        assert client.post(PREFIX + "/logout", headers=HEADERS).status_code == 204


def test_invalid_account_payload_is_not_echoed(tmp_path):
    with pilot(tmp_path) as client:
        response = client.post(
            PREFIX + "/register",
            auth=AUTH,
            headers=HEADERS,
            json={"email": "bad-email", "password": "private-short"},
        )
        assert response.status_code == 422
        assert "bad-email" not in response.text
        assert "private-short" not in response.text
