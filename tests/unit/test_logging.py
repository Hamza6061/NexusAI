"""Unit tests for NexusAI logging configuration."""

import logging
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from nexusai.core.config import Settings, get_settings
from nexusai.core.logging import configure_logging


@pytest.fixture(autouse=True)
def isolated_logging(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    """Isolate global logging and configuration state."""

    logger = logging.getLogger("nexusai")

    original_handlers = logger.handlers[:]
    original_level = logger.level
    original_propagation = logger.propagate

    for handler in original_handlers:
        logger.removeHandler(handler)

    for key in tuple(os.environ):
        if key.upper().startswith("NEXUSAI_"):
            monkeypatch.delenv(key, raising=False)

    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    yield

    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    for handler in original_handlers:
        logger.addHandler(handler)

    logger.setLevel(original_level)
    logger.propagate = original_propagation

    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("DEBUG", logging.DEBUG),
        ("INFO", logging.INFO),
        ("WARNING", logging.WARNING),
        ("ERROR", logging.ERROR),
        ("CRITICAL", logging.CRITICAL),
    ],
)
def test_logging_levels(level, expected):
    logger = configure_logging(Settings(log_level=level))

    assert logger.level == expected


def test_message_filtering(capsys):
    logger = configure_logging(Settings(log_level="INFO"))

    logger.debug("Hidden debug message")
    logger.info("Visible information")

    output = capsys.readouterr().err

    assert "Hidden debug message" not in output
    assert "Visible information" in output


def test_debug_logging(capsys):
    logger = configure_logging(Settings(log_level="DEBUG"))

    logger.debug("Debug information")

    assert "Debug information" in capsys.readouterr().err


def test_log_format(capsys):
    logger = configure_logging(Settings(log_level="INFO"))

    logger.info("Test message")

    output = capsys.readouterr().err.strip()

    timestamp, level, name, message = output.split(" | ", 3)

    datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S,%f")

    assert level == "INFO"
    assert name == "nexusai"
    assert message == "Test message"


def test_duplicate_handler_prevention():
    first = configure_logging()
    second = configure_logging()

    assert first is second

    handlers = [
        handler for handler in first.handlers if handler.get_name() == "nexusai.console"
    ]

    assert len(handlers) == 1


def test_logging_reconfiguration():
    logger = configure_logging(Settings(log_level="INFO"))

    updated = configure_logging(Settings(log_level="ERROR"))

    assert logger is updated
    assert updated.level == logging.ERROR
    handlers = [
        handler
        for handler in updated.handlers
        if handler.get_name() == "nexusai.console"
    ]

    assert len(handlers) == 1
    assert handlers[0].level == logging.ERROR


def test_child_module_logging(capsys):
    configure_logging(Settings(log_level="INFO"))

    child_logger = logging.getLogger("nexusai.application")

    child_logger.info("Child module message")

    output = capsys.readouterr().err

    assert "nexusai.application" in output
    assert "Child module message" in output


def test_environment_logging_level(monkeypatch):
    monkeypatch.setenv("NEXUSAI_LOG_LEVEL", "ERROR")

    logger = configure_logging()

    assert logger.level == logging.ERROR


def test_preserves_unrelated_handler():
    logger = logging.getLogger("nexusai")
    unrelated = logging.NullHandler()
    logger.addHandler(unrelated)

    configured = configure_logging()

    assert unrelated in configured.handlers
    assert configure_logging() is configured
