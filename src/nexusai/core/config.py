"""Centralised application configuration for NexusAI."""

from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
from typing import Literal

from pydantic import Field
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

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @property
    def app_version(self) -> str:
        """Return the installed application version."""
        return version("nexusai")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
