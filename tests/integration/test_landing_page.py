"""The product preview is static and never opens the private workspace."""

from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from nexusai.api.main import create_app
from nexusai.core.config import Settings

ORIGIN = "https://nexus.example"
AUTH = ("nexus", "A" * 43)


def test_landing_assets_require_owner_but_not_an_account(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            environment="production",
            data_dir=tmp_path,
            deployment_origin=ORIGIN,
            deployment_token=SecretStr(AUTH[1]),
            private_accounts_enabled=True,
            tenant_workspaces_enabled=True,
        )
    )
    with TestClient(app, base_url=ORIGIN) as client:
        for path in ("/welcome", "/landing.css"):
            assert client.get(path).status_code == 401
            assert client.get(path, auth=("nexus", "wrong")).status_code == 401
        client.auth = AUTH
        page = client.get("/welcome")
        stylesheet = client.get("/landing.css")
        assert page.status_code == stylesheet.status_code == 200
        assert "Nexumetria" in page.text
        assert "Public registrations are not open." in page.text
        assert 'href="/"' in page.text
        assert page.headers["content-type"].startswith("text/html")
        assert stylesheet.headers["content-type"].startswith("text/css")
        for response in (page, stylesheet):
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert (
                "frame-ancestors 'none'" in response.headers["content-security-policy"]
            )
            assert "set-cookie" not in response.headers
        cross_origin = client.get(
            "/welcome", headers={"Origin": "https://elsewhere.example"}
        )
        assert cross_origin.status_code == 403
        assert client.post("/welcome", headers={"Origin": ORIGIN}).status_code == 401
        root = client.get("/", follow_redirects=False)
        assert root.status_code == 303
        assert root.headers["location"] == "/accounts"
        for path in ("/api/v1/documents", "/api/v1/workspace/context", "/workspace.js"):
            assert client.get(path).status_code == 401
        assert not (tmp_path / "accounts").exists()
        assert not (tmp_path / "tenants").exists()


def test_development_preview_keeps_existing_workspace(tmp_path: Path) -> None:
    app = create_app(Settings(environment="testing", data_dir=tmp_path))
    with TestClient(app) as client:
        page = client.get("/welcome")
        assert page.status_code == 200
        workspace = client.get("/")
        assert workspace.status_code == 200
        assert 'href="/welcome"' in workspace.text
        assert 'id="chat-form"' in workspace.text
        assert client.get("/landing.css").status_code == 200
        assert client.get("/accounts").status_code == 404
