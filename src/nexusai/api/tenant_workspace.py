"""Resolve private workspace ownership exclusively from an authenticated session."""

from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import cast
from uuid import UUID

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from nexusai.core.config import Settings
from nexusai.core.exceptions import UsageLimitError, UsageUnavailableError
from nexusai.core.usage_context import cloud_meter
from nexusai.infrastructure.repositories.account_store import (
    COOKIE_NAME,
    Account,
    SQLiteAccountStore,
    session_digest,
)
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger

# Count heavy HTTP operations, including requests that fail after admission.
# All OpenAI calls additionally reserve independently at the provider boundary.
METERED_OPERATIONS = {
    ("POST", "/api/v1/chat"),
    ("POST", "/api/v1/chat/stream"),
    ("POST", "/api/v1/ask"),
    ("POST", "/api/v1/ask/stream"),
    ("POST", "/api/v1/vision"),
    ("POST", "/api/v1/documents"),
    ("POST", "/api/v1/search"),
}

WORKSPACE_HEADER = "X-NexusAI-Workspace"
INVALID_HEADER = {"X-NexusAI-Workspace-Invalid": "1", "Cache-Control": "no-store"}

# Exact method/path pairs. Future routes are protected by default.
ACCOUNT_ROUTES = {
    ("GET", "/accounts"),
    ("GET", "/accounts.css"),
    ("GET", "/accounts.js"),
    ("GET", "/api/v1/accounts/me"),
    ("GET", "/api/v1/accounts/capabilities"),
    ("POST", "/api/v1/accounts/login"),
    ("POST", "/api/v1/accounts/register"),
    ("POST", "/api/v1/accounts/logout"),
    ("POST", "/api/v1/accounts/email/register/request"),
    ("POST", "/api/v1/accounts/email/register/complete"),
    ("POST", "/api/v1/accounts/email/reset/request"),
    ("POST", "/api/v1/accounts/email/reset/complete"),
    ("GET", "/health"),
}
# Only static, non-personalised preview assets bypass the account session.
# The outer private owner gate still applies to both paths.
LANDING_ROUTES = {
    ("GET", "/welcome"),
    ("GET", "/landing.css"),
}
BOOTSTRAP_ROUTES = {
    ("GET", "/"),
    ("GET", "/workspace.css"),
    ("GET", "/workspace.js"),
    ("GET", "/workspace-session.js"),
    ("GET", "/markdown.js"),
    ("GET", "/answer-content.js"),
    ("GET", "/answer-pdf.js"),
    ("GET", "/answer-office.js"),
    ("GET", "/chat-stream.js"),
    ("GET", "/api/v1/workspace/context"),
    ("GET", "/admin"),
    ("GET", "/admin.css"),
    ("GET", "/admin.js"),
    ("GET", "/api/v1/admin/context"),
}


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    account_id: str
    data_dir: Path


def workspace_context(request: Request) -> WorkspaceContext | None:
    settings = cast(Settings, request.app.state.settings)
    if not settings.tenant_workspaces_enabled:
        return None
    context = getattr(request.state, "workspace_context", None)
    if not isinstance(context, WorkspaceContext):
        raise HTTPException(status_code=401)
    return context


def workspace_usage(request: Request) -> SQLiteUsageLedger | None:
    settings = cast(Settings, request.app.state.settings)
    if not settings.usage_limits_enabled:
        return None
    context = workspace_context(request)
    ledger = getattr(request.state, "usage_ledger", None)
    if (
        context is None
        or not isinstance(ledger, SQLiteUsageLedger)
        or ledger.account_id != context.account_id
    ):
        raise UsageUnavailableError()
    return ledger


class TenantWorkspaceMiddleware:
    """Require an account for every protected HTTP route, not just the UI."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    def _account(self, token: str) -> Account | None:
        return SQLiteAccountStore(
            self.settings.data_dir / "accounts" / "accounts.sqlite3"
        ).active_account(token, int(time()))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        if state.get("deployment_authenticated") is not True:
            await JSONResponse(
                {"detail": "Private owner access required."},
                status_code=401,
                headers=INVALID_HEADER,
            )(scope, receive, send)
            return

        route = (scope["method"], scope["path"])
        if route in ACCOUNT_ROUTES or route in LANDING_ROUTES:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        token = request.cookies.get(COOKIE_NAME, "")
        account = (
            await run_in_threadpool(self._account, token)
            if session_digest(token) is not None
            else None
        )
        if account is None:
            if route == ("GET", "/"):
                await RedirectResponse(
                    "/accounts", status_code=303, headers=INVALID_HEADER
                )(scope, receive, send)
            else:
                await JSONResponse(
                    {"detail": "Sign in to your private workspace."},
                    status_code=401,
                    headers=INVALID_HEADER,
                )(scope, receive, send)
            return

        # The account identifier originates in SQLite, never a browser path or header.
        try:
            identifier = UUID(account.id)
            valid_id = identifier.version == 4 and identifier.hex == account.id
        except ValueError:
            valid_id = False
        if not valid_id:
            await JSONResponse(
                {"detail": "Workspace unavailable."},
                status_code=503,
                headers=INVALID_HEADER,
            )(scope, receive, send)
            return

        # This header is NOT a credential; it binds a tab to its original identity.
        if route not in BOOTSTRAP_ROUTES and request.headers.getlist(
            WORKSPACE_HEADER
        ) != [account.id]:
            await JSONResponse(
                {"detail": "Workspace changed. Sign in again."},
                status_code=409,
                headers=INVALID_HEADER,
            )(scope, receive, send)
            return

        root = self.settings.data_dir / "tenants" / account.id
        state["workspace_context"] = WorkspaceContext(account.id, root)
        state["workspace_account"] = account
        if not self.settings.usage_limits_enabled:
            await self.app(scope, receive, send)
            return

        ledger = SQLiteUsageLedger(
            self.settings.data_dir / "usage" / "usage.sqlite3",
            account.id,
            account.quotas.effective(self.settings),
        )
        state["usage_ledger"] = ledger
        if route in METERED_OPERATIONS:
            try:
                await run_in_threadpool(ledger.admit_request)
            except (UsageLimitError, UsageUnavailableError) as error:
                await JSONResponse(
                    error.to_public_dict(),
                    status_code=429 if isinstance(error, UsageLimitError) else 503,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return

        binding = cloud_meter.set(ledger)
        try:
            await self.app(scope, receive, send)
        finally:
            cloud_meter.reset(binding)
