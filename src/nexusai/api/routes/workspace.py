"""Local NexusAI browser workspace."""

from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from nexusai.api.tenant_workspace import workspace_context

router = APIRouter(include_in_schema=False)

WEB_DIRECTORY = Path(__file__).resolve().parents[1] / "web"

WORKSPACE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "connect-src 'self'; "
        "img-src 'self' blob:; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    ),
}


@router.get("/welcome")
def landing_page() -> FileResponse:
    """Serve a static, non-personalised private pilot preview."""
    return FileResponse(
        WEB_DIRECTORY / "landing.html",
        media_type="text/html",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/landing.css")
def landing_styles() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "landing.css",
        media_type="text/css",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/")
def workspace() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "index.html",
        media_type="text/html",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/workspace.css")
def workspace_styles() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "workspace.css",
        media_type="text/css",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/workspace.js")
def workspace_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "workspace.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/markdown.js")
def markdown_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "markdown.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/answer-content.js")
def answer_content_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "answer-content.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/answer-office.js")
def answer_office_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "answer-office.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/answer-pdf.js")
def answer_pdf_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "answer-pdf.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/chat-stream.js")
def chat_stream_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "chat-stream.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/workspace-session.js")
def workspace_session_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "workspace-session.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )


@router.get("/api/v1/workspace/context")
def workspace_identity(
    request: Request, response: Response
) -> dict[str, str | bool | None]:
    response.headers["Cache-Control"] = "no-store"
    context = workspace_context(request)
    return {
        "isolated": context is not None,
        "account_id": context.account_id if context is not None else None,
    }
