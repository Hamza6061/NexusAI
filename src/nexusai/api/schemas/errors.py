"""Standardised API error response schema."""

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Represent a safe, client-facing application error."""

    code: str
    message: str
