"""Owner-protected pilot registration, login and session lifecycle."""

from time import time
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from nexusai.api.routes.workspace import WEB_DIRECTORY, WORKSPACE_HEADERS
from nexusai.api.schemas.accounts import AccountCredentials, AccountResponse
from nexusai.application.services.passwords import (
    hash_password,
    verify_password,
    verify_unknown_password,
)
from nexusai.core.config import Settings
from nexusai.infrastructure.repositories.account_store import (
    COOKIE_NAME,
    Account,
    AccountUnavailable,
    SQLiteAccountStore,
)


def require_private_pilot(request: Request) -> None:
    settings = cast(Settings, request.app.state.settings)
    if (
        settings.environment != "production"
        or not settings.private_accounts_enabled
        or getattr(request.state, "deployment_authenticated", False) is not True
    ):
        raise HTTPException(status_code=404)


router = APIRouter(
    dependencies=[Depends(require_private_pilot)],
    include_in_schema=False,
)


def account_store(request: Request) -> SQLiteAccountStore:
    settings = cast(Settings, request.app.state.settings)
    return SQLiteAccountStore(settings.data_dir / "accounts" / "accounts.sqlite3")


Store = Annotated[SQLiteAccountStore, Depends(account_store)]


@router.get("/accounts")
def account_page() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "accounts.html",
        media_type="text/html",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/accounts.css")
def account_styles() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "accounts.css",
        media_type="text/css",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/accounts.js")
def account_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "accounts.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.post("/api/v1/accounts/register", status_code=201)
def register(payload: AccountCredentials, store: Store) -> AccountResponse:
    digest = hash_password(payload.password.get_secret_value())
    try:
        account = store.register(payload.email, digest, int(time()))
    except AccountUnavailable:
        raise HTTPException(status_code=409) from None
    return AccountResponse.model_validate(account)


@router.post("/api/v1/accounts/login")
def login(
    payload: AccountCredentials, request: Request, response: Response, store: Store
) -> AccountResponse:
    password = payload.password.get_secret_value()
    credential = store.credentials(payload.email)
    if credential is None:
        verify_unknown_password(password)
        raise HTTPException(status_code=401)
    if not verify_password(password, credential.password_hash):
        raise HTTPException(status_code=401)

    try:
        token = store.start_session(
            credential.account.id, request.cookies.get(COOKIE_NAME), int(time())
        )
    except AccountUnavailable:
        raise HTTPException(status_code=401) from None
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        secure=True,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return AccountResponse.model_validate(credential.account)


def authenticated_account(request: Request, store: Store) -> Account:
    """Reusable session check, still subordinate to the private owner gate."""
    require_private_pilot(request)
    account = store.active_account(request.cookies.get(COOKIE_NAME), int(time()))
    if account is None:
        raise HTTPException(status_code=401)
    return account


SignedInAccount = Annotated[Account, Depends(authenticated_account)]


@router.get("/api/v1/accounts/me")
def current_account(account: SignedInAccount) -> AccountResponse:
    return AccountResponse.model_validate(account)


@router.post("/api/v1/accounts/logout", status_code=204, response_class=Response)
def logout(request: Request, store: Store) -> Response:
    store.end_session(request.cookies.get(COOKIE_NAME))
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE_NAME, path="/", secure=True, httponly=True, samesite="strict"
    )
    return response
