"""Unit tests for NexusAI application configuration."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from nexusai.core.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolated_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    """Isolate configuration tests from the user's environment."""

    for key in tuple(os.environ):
        if key.upper().startswith("NEXUSAI_"):
            monkeypatch.delenv(key, raising=False)

    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    yield

    get_settings.cache_clear()


def test_default_settings():
    settings = Settings()

    assert settings.app_name == "NexusAI"
    assert settings.app_version == "0.1.0"
    assert settings.environment == "development"
    assert settings.debug is False
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.data_dir == Path("data")
    assert settings.log_level == "INFO"
    assert settings.hybrid_retrieval is False


def test_environment_override(monkeypatch):
    monkeypatch.setenv("NEXUSAI_API_PORT", "9000")
    monkeypatch.setenv("NEXUSAI_ENVIRONMENT", "testing")
    monkeypatch.setenv("NEXUSAI_DEBUG", "true")
    monkeypatch.setenv("NEXUSAI_HYBRID_RETRIEVAL", "true")

    settings = Settings()

    assert settings.api_port == 9000
    assert settings.environment == "testing"
    assert settings.debug is True
    assert settings.hybrid_retrieval is True


def test_dotenv_loading():
    Path(".env").write_text(
        "NEXUSAI_API_PORT=9001\n",
        encoding="utf-8",
    )

    assert Settings().api_port == 9001


def test_environment_precedence(monkeypatch):
    Path(".env").write_text(
        "NEXUSAI_API_PORT=9001\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("NEXUSAI_API_PORT", "9002")

    assert Settings().api_port == 9002


def test_constructor_precedence(monkeypatch):
    monkeypatch.setenv("NEXUSAI_API_PORT", "9002")

    assert Settings(api_port=9003).api_port == 9003


@pytest.mark.parametrize(
    "port",
    ["-1", "0", "65536", "invalid"],
)
def test_invalid_ports(monkeypatch, port):
    monkeypatch.setenv("NEXUSAI_API_PORT", port)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("NEXUSAI_ENVIRONMENT", "invalid"),
        ("NEXUSAI_LOG_LEVEL", "invalid"),
    ],
)
def test_invalid_options(monkeypatch, key, value):
    monkeypatch.setenv(key, value)

    with pytest.raises(ValidationError):
        Settings()


def test_frozen_settings():
    settings = Settings()

    with pytest.raises(ValidationError):
        settings.api_port = 9000


def test_unknown_dotenv_field():
    Path(".env").write_text(
        "NEXUSAI_UNKNOWN_SETTING=true\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError):
        Settings()


def test_cached_settings(monkeypatch):
    first = get_settings()
    second = get_settings()

    assert first is second

    monkeypatch.setenv("NEXUSAI_API_PORT", "9000")
    get_settings.cache_clear()

    updated = get_settings()

    assert updated is not first
    assert updated.api_port == 9000
