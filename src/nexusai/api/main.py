"""NexusAI FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from nexusai.api.error_handlers import register_exception_handlers
from nexusai.api.middleware import RequestTracingMiddleware
from nexusai.api.routes.health import router as health_router
from nexusai.core.config import Settings, get_settings
from nexusai.core.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured NexusAI application."""

    config = get_settings() if settings is None else settings

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger = configure_logging(config)

        logger.info(
            "%s %s starting",
            config.app_name,
            config.app_version,
        )

        try:
            yield
        finally:
            logger.info("%s shutting down", config.app_name)

    app = FastAPI(
        title=config.app_name,
        version=config.app_version,
        description="A modular agentic AI and document intelligence platform.",
        debug=config.debug and config.environment != "production",
        lifespan=lifespan,
    )

    app.state.settings = config
    register_exception_handlers(app)
    app.add_middleware(RequestTracingMiddleware)
    app.include_router(health_router)

    return app
