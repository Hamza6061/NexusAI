"""Private administrator endpoints; owner gate, session, role and tab binding."""

from time import time
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, model_validator

from nexusai.api.routes.accounts import Store
from nexusai.api.routes.workspace import WEB_DIRECTORY, WORKSPACE_HEADERS
from nexusai.api.schemas.accounts import AccountEmail
from nexusai.api.tenant_workspace import workspace_context
from nexusai.core.account_policy import AccountQuotas
from nexusai.core.config import Settings
from nexusai.core.operations_metrics import OperationsMetrics
from nexusai.infrastructure.repositories.account_store import (
    Account,
    AccountMissing,
    AdministrationConflict,
    Invitation,
)
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger


def require_admin(request: Request) -> Account:
    settings = cast(Settings, request.app.state.settings)
    if not settings.administration_enabled:
        raise HTTPException(status_code=404)
    context = workspace_context(request)
    account = getattr(request.state, "workspace_account", None)
    if (
        getattr(request.state, "deployment_authenticated", False) is not True
        or context is None
        or not isinstance(account, Account)
        or account.id != context.account_id
        or account.role != "admin"
        or account.status != "active"
    ):
        raise HTTPException(status_code=403)
    return account


Admin = Annotated[Account, Depends(require_admin)]
router = APIRouter(dependencies=[Depends(require_admin)], include_in_schema=False)


class AccountAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    action: Literal["suspend", "activate", "revoke_sessions", "set_quotas"]
    quotas: AccountQuotas | None = None

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        if (self.action == "set_quotas") != (self.quotas is not None):
            raise ValueError("Quota overrides are required only for set_quotas.")
        return self


def _public(account: Account) -> dict[str, object]:
    # Deliberate whitelist: never serialize credential rows or session tokens.
    return {
        "id": account.id,
        "email": account.email,
        "created_at": account.created_at,
        "role": account.role,
        "status": account.status,
        "quotas": account.quotas.overrides(),
    }


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _ledger(settings: Settings, account: Account) -> SQLiteUsageLedger:
    return SQLiteUsageLedger(
        settings.data_dir / "usage" / "usage.sqlite3",
        account.id,
        account.quotas.effective(settings),
    )


@router.get("/admin")
def admin_page() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "admin.html", media_type="text/html", headers=WORKSPACE_HEADERS
    )


@router.get("/admin.css")
def admin_styles() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "admin.css", media_type="text/css", headers=WORKSPACE_HEADERS
    )


@router.get("/admin.js")
def admin_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "admin.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/api/v1/admin/context")
def admin_context(account: Admin) -> dict[str, str]:
    return {"account_id": account.id, "role": account.role}


@router.get("/api/v1/admin/overview")
def overview(request: Request, store: Store, account: Admin) -> dict[str, object]:
    settings = _settings(request)
    return {
        "accounts": [_public(member) for member in store.list_accounts()],
        "usage": _ledger(settings, account).deployment_summary(),
        "quota_defaults": {
            key: getattr(settings, key) for key in AccountQuotas.model_fields
        },
    }


@router.get("/api/v1/admin/metrics")
def operational_metrics(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    metrics = cast(OperationsMetrics, request.app.state.operations_metrics)
    return metrics.snapshot()


@router.get("/api/v1/admin/accounts/{identifier}")
def read_account(identifier: UUID, request: Request, store: Store) -> dict[str, object]:
    try:
        account = store.get_account(identifier.hex)
    except AccountMissing:
        raise HTTPException(status_code=404) from None
    return {
        "account": _public(account),
        "usage": _ledger(_settings(request), account).summary(),
    }


@router.post("/api/v1/admin/accounts/{identifier}/controls")
def update_account(
    identifier: UUID,
    payload: AccountAction,
    request: Request,
    store: Store,
    administrator: Admin,
) -> dict[str, object]:
    if payload.quotas is not None and not payload.quotas.within_defaults(
        _settings(request)
    ):
        raise HTTPException(status_code=422)
    try:
        account = store.manage_account(
            administrator.id,
            identifier.hex,
            payload.action,
            int(time()),
            payload.quotas,
        )
    except AccountMissing:
        raise HTTPException(status_code=404) from None
    except AdministrationConflict:
        raise HTTPException(status_code=409) from None
    return _public(account)


@router.get("/api/v1/admin/audit")
def audit_log(
    store: Store,
    before: Annotated[int | None, Query(ge=1, le=9_223_372_036_854_775_807)] = None,
) -> dict[str, object]:
    events = store.audit(before=before)
    return {"events": events}


def _public_invitation(invitation: Invitation) -> dict[str, object]:
    return {
        "id": invitation.id,
        "email": invitation.email,
        "created_at": invitation.created_at,
        "expires_at": invitation.expires_at,
    }


@router.get("/api/v1/admin/invitations")
def invitations(
    request: Request, store: Store, administrator: Admin
) -> dict[str, object]:
    try:
        active = store.list_invitations(administrator.id, int(time()))
    except (AccountMissing, AdministrationConflict):
        raise HTTPException(status_code=403) from None
    return {
        "registration_mode": _settings(request).registration_mode,
        "invitations": [_public_invitation(invitation) for invitation in active],
    }


@router.post("/api/v1/admin/invitations", status_code=201)
def issue_invitation(
    payload: AccountEmail, request: Request, store: Store, administrator: Admin
) -> dict[str, object]:
    if _settings(request).registration_mode != "invitation":
        raise HTTPException(status_code=409)
    try:
        invitation, token = store.issue_invitation(
            administrator.id, payload.email, int(time())
        )
    except (AccountMissing, AdministrationConflict):
        raise HTTPException(status_code=409) from None
    # Only the creating, authenticated administrator receives the raw secret.
    # The private deployment middleware applies Cache-Control: no-store.
    return {"invitation": _public_invitation(invitation), "code": token}


@router.post("/api/v1/admin/invitations/{identifier}/revoke", status_code=204)
def revoke_invitation(identifier: UUID, store: Store, administrator: Admin) -> Response:
    try:
        store.revoke_invitation(administrator.id, identifier.hex, int(time()))
    except AccountMissing:
        raise HTTPException(status_code=404) from None
    except AdministrationConflict:
        raise HTTPException(status_code=403) from None
    return Response(status_code=204)
