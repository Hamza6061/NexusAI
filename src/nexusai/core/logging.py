"""Centralised logging configuration for NexusAI."""

import logging

from nexusai.core.config import Settings, get_settings

LOGGER_NAME = "nexusai"
HANDLER_NAME = "nexusai.console"

LOG_FORMAT = (
    "%(asctime)s | %(levelname)s | "
    "%(name)s | %(message)s"
)


def configure_logging(
    settings: Settings | None = None,
) -> logging.Logger:
    """Configure and return the NexusAI application logger."""

    if settings is None:
        settings = get_settings()

    logger = logging.getLogger(LOGGER_NAME)

    logger.setLevel(settings.log_level)
    logger.propagate = False

    for handler in logger.handlers:
        if handler.get_name() == HANDLER_NAME:
            break
    else:
        handler = logging.StreamHandler()
        handler.set_name(HANDLER_NAME)
        logger.addHandler(handler)

    handler.setLevel(settings.log_level)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))

    return logger
