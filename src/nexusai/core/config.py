"""Centralised application configuration for NexusAI."""

import re
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated application settings."""

    model_config = SettingsConfigDict(
        env_prefix="NEXUSAI_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_name: str = "NexusAI"

    environment: Literal["development", "testing", "production"] = "development"

    debug: bool = False

    cloud_enabled: bool = False
    cloud_model: Literal["gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra"] = "gpt-6.2-sol"

    api_host: str = "127.0.0.1"

    api_port: int = Field(
        default=8000,
        ge=1,
        le=65535,
    )

    data_dir: Path = Path("data")

    hybrid_retrieval: bool = False

    web_search_enabled: bool = False

    # Private, single-owner deployment. Never reuse the cloud provider key.
    private_accounts_enabled: bool = False
    tenant_workspaces_enabled: bool = False
    deployment_origin: str | None = None
    deployment_token: SecretStr | None = None
    deployment_requests_per_minute: int = Field(default=12, ge=1, le=120)
    deployment_requests_per_day: int = Field(default=150, ge=1, le=5000)
    deployment_max_inflight: int = Field(default=2, ge=1, le=8)

    @field_validator("deployment_origin")
    @classmethod
    def validate_deployment_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname or ""
            port = parsed.port
            if (
                parsed.scheme != "https"
                or not hostname
                or len(hostname) > 253
                or any(
                    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in hostname.split(".")
                )
                or port == 0
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in {"", "/"}
                or any(character in value for character in "?#\\")
                or any(character.isspace() for character in value)
            ):
                raise ValueError("Invalid origin")
            authority = hostname if port in {None, 443} else f"{hostname}:{port}"
            if parsed.netloc.lower() not in {authority, f"{hostname}:443"}:
                raise ValueError("Invalid authority")
        except ValueError:
            raise ValueError("Deployment origin must be a bare HTTPS origin.") from None
        return f"https://{authority}"

    @field_validator("deployment_token")
    @classmethod
    def validate_deployment_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(
            r"[A-Za-z0-9_-]{43,128}", value.get_secret_value()
        ):
            raise ValueError("Generate a separate URL-safe deployment token.")
        return value

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @model_validator(mode="after")
    def validate_workspace_mode(self) -> Self:
        if self.tenant_workspaces_enabled and (
            self.environment != "production" or not self.private_accounts_enabled
        ):
            raise ValueError("Tenant workspaces require production private accounts.")
        return self

    @property
    def app_version(self) -> str:
        """Return the installed application version."""
        return version("nexusai")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
