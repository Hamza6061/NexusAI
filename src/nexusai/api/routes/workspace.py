"""Local NexusAI browser workspace."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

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


@router.get("/chat-stream.js")
def chat_stream_script() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "chat-stream.js",
        media_type="application/javascript",
        headers=WORKSPACE_HEADERS,
    )
