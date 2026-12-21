"""Application health-check endpoint."""

from typing import cast

from fastapi import APIRouter, Request

from nexusai.api.schemas.health import HealthResponse
from nexusai.core.config import Settings

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse:
    """Confirm that the application is responding."""

    settings = cast(Settings, request.app.state.settings)

    return HealthResponse(
        service=settings.app_name,
        version=settings.app_version,
    )
