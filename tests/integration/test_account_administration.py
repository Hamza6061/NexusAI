"""Owner + administrator checks against real sessions and SQLite stores."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from nexusai.api import cloud_chat
from nexusai.api.main import create_app
from nexusai.core.config import Settings
from nexusai.core.maintenance import MaintenanceBusy, maintenance_lock
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel
from nexusai.infrastructure.repositories.account_store import SQLiteAccountStore

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)
HEADERS = {"Origin": ORIGIN}
WORKSPACE = "X-NexusAI-Workspace"
PASSWORD = "private administrative testing password"
PREFIX = "/api/v1/admin"


def configuration(root, **overrides):
    return Settings(
        **{
            "environment": "production",
            "data_dir": root,
            "deployment_origin": ORIGIN,
            "deployment_token": SecretStr(AUTH[1]),
            "deployment_requests_per_minute": 120,
            "private_accounts_enabled": True,
            "tenant_workspaces_enabled": True,
            "usage_limits_enabled": True,
            "administration_enabled": True,
            **overrides,
        }
    )


def store_at(path: Path):
    return SQLiteAccountStore(path / "accounts" / "accounts.sqlite3")


def login(client, email):
    client.auth = AUTH
    r = client.post(
        "/api/v1/accounts/login",
        headers=HEADERS,
        json={
            "email": email,
            "password": PASSWORD,
        },
    )
    assert r.status_code == 200, r.text
    identifier = r.json()["id"]
    client.headers[WORKSPACE] = identifier
    return identifier


def prepare(root):
    # Register existing pre-administration accounts, then stop the server
    # and explicitly grant the role through the operator's local store.
    with TestClient(
        create_app(configuration(root, administration_enabled=False)), base_url=ORIGIN
    ) as client:
        client.auth = AUTH
        ids = []
        for email in ("admin@example.test", "user@example.test"):
            result = client.post(
                "/api/v1/accounts/register",
                headers=HEADERS,
                json={
                    "email": email,
                    "password": PASSWORD,
                },
            )
            assert result.status_code == 201
            ids.append(result.json()["id"])
        login(client, "admin@example.test")
        assert client.get(PREFIX + "/context").status_code == 404
        with pytest.raises(MaintenanceBusy), maintenance_lock(root, exclusive=True):
            pass
    with maintenance_lock(root, exclusive=True):
        store_at(root).operator_role(ids[0], "admin", 1000)
    return ids


def test_admin_requires_owner_session_role_and_tab_binding(tmp_path):
    aid, uid = prepare(tmp_path)
    app = create_app(configuration(tmp_path))
    with (
        TestClient(app, base_url=ORIGIN) as admin,
        TestClient(app, base_url=ORIGIN) as user,
    ):
        assert admin.get("/admin").status_code == 401
        admin.auth = AUTH
        assert admin.get("/admin").status_code == 401
        assert login(admin, "admin@example.test") == aid
        assert login(user, "user@example.test") == uid
        for path in (
            "/admin",
            "/admin.css",
            "/admin.js",
            PREFIX + "/context",
            PREFIX + "/overview",
            PREFIX + "/audit",
        ):
            assert user.get(path).status_code == 403, path
        assert (
            user.get(PREFIX + "/overview", headers={WORKSPACE: aid}).status_code == 409
        )
        assert (
            admin.get(PREFIX + "/overview", headers={WORKSPACE: uid}).status_code == 409
        )
        assert admin.get("/admin").status_code == 200
        assert (
            "form-action 'self'"
            in admin.get("/admin").headers["content-security-policy"]
        )
        assert admin.get("/admin.js").status_code == 200
        assert admin.get("/admin.css").status_code == 200
        assert admin.get(PREFIX + "/context").json() == {
            "account_id": aid,
            "role": "admin",
        }
        overview = admin.get(PREFIX + "/overview")
        assert overview.status_code == 200, overview.text
        assert overview.headers["cache-control"] == "no-store"
        assert {a["id"] for a in overview.json()["accounts"]} == {aid, uid}
        assert PASSWORD not in overview.text and "password_hash" not in overview.text
        assert admin.get(PREFIX + "/accounts/" + uid).status_code == 200
        assert admin.get(PREFIX + "/accounts/invalid").status_code == 422
        target = PREFIX + "/accounts/" + uid + "/controls"
        assert (
            user.post(target, json={"action": "suspend"}, headers=HEADERS).status_code
            == 403
        )
        assert admin.post(target, json={"action": "suspend"}).status_code == 403
        assert (
            admin.post(
                target, json={"action": "suspend", "role": "admin"}, headers=HEADERS
            ).status_code
            == 422
        )
        assert (
            admin.post(
                PREFIX + "/accounts/" + aid + "/controls",
                json={"action": "suspend"},
                headers=HEADERS,
            ).status_code
            == 409
        )
        assert (
            user.post(
                "/api/v1/accounts/register",
                headers=HEADERS,
                json={
                    "email": "attacker@example.test",
                    "password": PASSWORD,
                    "role": "admin",
                },
            ).status_code
            == 422
        )


def test_suspension_revocation_activation_and_audit(tmp_path):
    aid, uid = prepare(tmp_path)
    app = create_app(configuration(tmp_path))
    with (
        TestClient(app, base_url=ORIGIN) as admin,
        TestClient(app, base_url=ORIGIN) as user,
    ):
        login(admin, "admin@example.test")
        login(user, "user@example.test")
        path = PREFIX + "/accounts/" + uid + "/controls"
        original_cookie = user.cookies.get("__Host-nexusai-account")
        response = admin.post(path, json={"action": "suspend"}, headers=HEADERS)
        assert response.status_code == 200 and response.json()["status"] == "suspended"
        assert user.get("/api/v1/accounts/me").status_code == 401
        assert user.get("/api/v1/usage").status_code == 401
        denied = user.post(
            "/api/v1/accounts/login",
            headers=HEADERS,
            json={
                "email": "user@example.test",
                "password": PASSWORD,
            },
        )
        assert denied.status_code == 401 and "set-cookie" not in denied.headers
        assert (
            admin.post(path, json={"action": "activate"}, headers=HEADERS).status_code
            == 200
        )
        assert user.get("/api/v1/accounts/me").status_code == 401
        login(user, "user@example.test")
        assert user.cookies.get("__Host-nexusai-account") != original_cookie
        assert (
            admin.post(
                path, json={"action": "revoke_sessions"}, headers=HEADERS
            ).status_code
            == 200
        )
        assert user.get("/api/v1/accounts/me").status_code == 401
        events = admin.get(PREFIX + "/audit").json()["events"]
        assert [e["action"] for e in events] == [
            "revoke_sessions",
            "activate",
            "suspend",
            "set_role",
        ]
        assert all(e["actor_id"] == aid and e["target_id"] == uid for e in events[:3])
        before = events[0]["id"]
        assert (
            len(
                admin.get(PREFIX + "/audit", params={"before": before}).json()["events"]
            )
            == 3
        )
        assert PASSWORD not in json.dumps(events)
    with TestClient(create_app(configuration(tmp_path)), base_url=ORIGIN) as admin:
        login(admin, "admin@example.test")
        assert len(admin.get(PREFIX + "/audit").json()["events"]) == 4


def test_override_applies_to_real_paid_call_boundary(tmp_path, monkeypatch):
    _, uid = prepare(tmp_path)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-6.2-sol",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Hello."}],
                    }
                ],
                "usage": {"input_tokens": 10, "output_tokens": 20},
            },
        )

    def model(**kwargs):
        return OpenAIResponsesModel(
            api_key="test-key", transport=httpx.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(cloud_chat, "OpenAIResponsesModel", model)
    config = configuration(
        tmp_path,
        cloud_enabled=True,
        usage_input_rate_microusd=1_000_000,
        usage_output_rate_microusd=2_000_000,
        usage_web_rate_microusd=10_000,
        usage_input_reservation_tokens=1024,
    )
    with (
        TestClient(create_app(config), base_url=ORIGIN) as admin,
        TestClient(create_app(config), base_url=ORIGIN) as user,
    ):
        login(admin, "admin@example.test")
        login(user, "user@example.test")
        path = PREFIX + "/accounts/" + uid + "/controls"
        for bad in (
            {"usage_cloud_calls_per_day": True},
            {"usage_cloud_calls_per_day": "1"},
            {"usage_cloud_calls_per_day": 101},
            {"usage_global_budget_microusd": 9},
        ):
            r = admin.post(
                path, headers=HEADERS, json={"action": "set_quotas", "quotas": bad}
            )
            assert r.status_code == 422, r.text
        r = admin.post(
            path,
            headers=HEADERS,
            json={"action": "set_quotas", "quotas": {"usage_cloud_calls_per_day": 1}},
        )
        assert r.status_code == 200, r.text
        assert user.get("/api/v1/usage").json()["limits"]["cloud_calls_per_day"] == 1
        assert admin.get("/api/v1/usage").json()["limits"]["cloud_calls_per_day"] == 100
        payload = {"question": "Hello", "mode": "general"}
        assert (
            user.post("/api/v1/chat", headers=HEADERS, json=payload).status_code == 200
        )
        assert (
            user.post("/api/v1/chat", headers=HEADERS, json=payload).status_code == 429
        )
        assert len(calls) == 1
        overview = admin.get(PREFIX + "/overview").json()
        assert overview["usage"]["monthly"]["cloud_calls"] == 1
        assert overview["usage"]["monthly"]["estimated_microusd"] == 50
    with (
        TestClient(create_app(config), base_url=ORIGIN) as admin,
        TestClient(create_app(config), base_url=ORIGIN) as user,
    ):
        login(admin, "admin@example.test")
        login(user, "user@example.test")
        assert user.get("/api/v1/usage").json()["limits"]["cloud_calls_per_day"] == 1
        assert (
            user.post("/api/v1/chat", headers=HEADERS, json=payload).status_code == 429
        )
        r = admin.post(
            path, headers=HEADERS, json={"action": "set_quotas", "quotas": {}}
        )
        assert r.status_code == 200
        assert (
            user.post("/api/v1/chat", headers=HEADERS, json=payload).status_code == 200
        )
        assert len(calls) == 2


def test_invalid_administration_configuration(tmp_path):
    with pytest.raises(ValidationError):
        configuration(tmp_path, usage_limits_enabled=False)
