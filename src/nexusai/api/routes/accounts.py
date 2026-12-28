"""Owner-protected pilot registration, login and session lifecycle."""

import logging
from time import time
from typing import Annotated, cast

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import FileResponse

from nexusai.api.routes.workspace import WEB_DIRECTORY, WORKSPACE_HEADERS
from nexusai.api.schemas.accounts import (
    AccountCredentials,
    AccountEmail,
    AccountEmailCompletion,
    AccountRegistrationEmail,
    AccountResponse,
)
from nexusai.application.services.passwords import (
    hash_password,
    verify_password,
    verify_unknown_password,
)
from nexusai.core.config import Settings
from nexusai.domain.interfaces.account_email import AccountEmailSender, EmailPurpose
from nexusai.infrastructure.repositories.account_store import (
    COOKIE_NAME,
    EMAIL_CODE_SECONDS,
    Account,
    AccountUnavailable,
    SQLiteAccountStore,
)

logger = logging.getLogger(__name__)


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


@router.get("/api/v1/accounts/capabilities")
def account_capabilities(request: Request) -> dict[str, bool | str]:
    """Report the active private account flow without accessing account data."""
    settings = cast(Settings, request.app.state.settings)
    return {
        "email_lifecycle_enabled": (
            settings.account_email_enabled
            and request.app.state.account_email_sender is not None
        ),
        "registration_mode": settings.registration_mode,
    }


@router.post("/api/v1/accounts/register", status_code=201)
def register(
    payload: AccountCredentials, request: Request, store: Store
) -> AccountResponse:
    settings = cast(Settings, request.app.state.settings)
    if settings.registration_mode == "closed":
        raise HTTPException(status_code=403)
    if settings.registration_mode == "invitation" or settings.account_email_enabled:
        # Do not permit the old registration route to bypass mailbox proof.
        raise HTTPException(status_code=409)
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
            credential.account.id,
            request.cookies.get(COOKIE_NAME),
            int(time()),
            expected_password_hash=credential.password_hash,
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


def require_email_sender(request: Request) -> AccountEmailSender:
    settings = cast(Settings, request.app.state.settings)
    sender = cast(AccountEmailSender | None, request.app.state.account_email_sender)
    if not settings.account_email_enabled or sender is None:
        raise HTTPException(status_code=404)
    return sender


EmailSender = Annotated[AccountEmailSender, Depends(require_email_sender)]


def _deliver_code(
    sender: AccountEmailSender, email: str, purpose: EmailPurpose, code: str
) -> None:
    try:
        sender.send_code(email, purpose, code, EMAIL_CODE_SECONDS)
    except Exception:
        # Never include a recipient, secret, provider response or exception body.
        logger.warning("Account email delivery could not be confirmed.")


def _deliver_reset_notice(sender: AccountEmailSender, email: str) -> None:
    try:
        sender.send_reset_notice(email)
    except Exception:
        logger.warning("Account reset notification could not be confirmed.")


def _request_email_code(
    payload: AccountEmail,
    sender: AccountEmailSender,
    store: SQLiteAccountStore,
    tasks: BackgroundTasks,
    purpose: EmailPurpose,
    *,
    invitation: str | None = None,
    invite_required: bool = False,
) -> Response:
    code = store.issue_email_code(
        payload.email,
        purpose,
        int(time()),
        invitation=invitation,
        invite_required=invite_required,
    )
    if code is not None:
        # Delivery happens after the generic HTTP response; no mailbox or code
        # is returned to the requester, even when the delivery adapter fails.
        tasks.add_task(_deliver_code, sender, payload.email, purpose, code)
    return Response(status_code=202)


@router.post(
    "/api/v1/accounts/email/register/request", status_code=202, response_class=Response
)
def request_registration_code(
    payload: AccountRegistrationEmail,
    request: Request,
    sender: EmailSender,
    store: Store,
    tasks: BackgroundTasks,
) -> Response:
    settings = cast(Settings, request.app.state.settings)
    if settings.registration_mode == "closed":
        raise HTTPException(status_code=403)
    return _request_email_code(
        payload,
        sender,
        store,
        tasks,
        "register",
        invitation=(
            payload.invitation.get_secret_value()
            if payload.invitation is not None
            else None
        ),
        invite_required=settings.registration_mode == "invitation",
    )


@router.post("/api/v1/accounts/email/register/complete", status_code=201)
def complete_registration(
    payload: AccountEmailCompletion,
    request: Request,
    _sender: EmailSender,
    store: Store,
) -> AccountResponse:
    settings = cast(Settings, request.app.state.settings)
    if settings.registration_mode == "closed":
        raise HTTPException(status_code=403)
    digest = hash_password(payload.password.get_secret_value())
    account = store.register_verified(
        payload.code.get_secret_value(),
        digest,
        int(time()),
        invite_required=settings.registration_mode == "invitation",
    )
    if account is None:
        raise HTTPException(status_code=400)
    return AccountResponse.model_validate(account)


@router.post(
    "/api/v1/accounts/email/reset/request", status_code=202, response_class=Response
)
def request_reset_code(
    payload: AccountEmail, sender: EmailSender, store: Store, tasks: BackgroundTasks
) -> Response:
    return _request_email_code(payload, sender, store, tasks, "reset")


@router.post(
    "/api/v1/accounts/email/reset/complete", status_code=204, response_class=Response
)
def complete_reset(
    payload: AccountEmailCompletion,
    sender: EmailSender,
    store: Store,
    tasks: BackgroundTasks,
) -> Response:
    digest = hash_password(payload.password.get_secret_value())
    email = store.reset_verified_password(
        payload.code.get_secret_value(), digest, int(time())
    )
    if email is None:
        raise HTTPException(status_code=400)
    tasks.add_task(_deliver_reset_notice, sender, email)
    return Response(status_code=204)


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


def _onboarding(
    request: Request, store: SQLiteAccountStore, account: Account, *, complete: bool
) -> dict[str, bool]:
    if request.headers.getlist("X-NexusAI-Workspace") != [account.id]:
        raise HTTPException(status_code=409)
    try:
        pending = store.onboarding(
            account.id, request.cookies.get(COOKIE_NAME), int(time()), complete=complete
        )
    except AccountUnavailable:
        raise HTTPException(status_code=401) from None
    return {"pending": pending}


@router.get("/api/v1/accounts/onboarding")
def account_onboarding(
    request: Request, store: Store, account: SignedInAccount
) -> dict[str, bool]:
    return _onboarding(request, store, account, complete=False)


@router.post("/api/v1/accounts/onboarding/complete")
def complete_onboarding(
    request: Request, store: Store, account: SignedInAccount
) -> dict[str, bool]:
    return _onboarding(request, store, account, complete=True)


@router.post("/api/v1/accounts/logout", status_code=204, response_class=Response)
def logout(request: Request, store: Store) -> Response:
    store.end_session(request.cookies.get(COOKIE_NAME))
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE_NAME, path="/", secure=True, httponly=True, samesite="strict"
    )
    return response
