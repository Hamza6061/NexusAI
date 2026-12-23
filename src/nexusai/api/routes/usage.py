"""Read-only usage dashboard for the authenticated account."""

from fastapi import APIRouter, Request, Response

from nexusai.api.tenant_workspace import workspace_usage

router = APIRouter(prefix="/api/v1", tags=["Usage"])


@router.get("/usage")
def account_usage(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    ledger = workspace_usage(request)
    return {"enabled": False} if ledger is None else ledger.summary()
