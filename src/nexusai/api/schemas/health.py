"""Health-check response schema."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Represent the application's liveness status."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
