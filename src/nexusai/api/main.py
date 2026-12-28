"""NexusAI FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI

from nexusai.api.dependencies import RagRuntime, TenantRagRuntime
from nexusai.api.error_handlers import register_exception_handlers
from nexusai.api.middleware import RequestTracingMiddleware
from nexusai.api.private_deployment import PrivateDeploymentMiddleware
from nexusai.api.routes.accounts import router as accounts_router
from nexusai.api.routes.admin import router as admin_router
from nexusai.api.routes.assistant import router as assistant_router
from nexusai.api.routes.health import router as health_router
from nexusai.api.routes.intelligence import router as intelligence_router
from nexusai.api.routes.streaming import router as streaming_router
from nexusai.api.routes.usage import router as usage_router
from nexusai.api.routes.vision import router as vision_router
from nexusai.api.routes.workspace import router as workspace_router
from nexusai.api.tenant_workspace import TenantWorkspaceMiddleware
from nexusai.core.config import Settings, get_settings
from nexusai.core.logging import configure_logging
from nexusai.core.maintenance import maintenance_lock
from nexusai.core.operations_metrics import OperationsMetrics
from nexusai.domain.interfaces.account_email import AccountEmailSender

if TYPE_CHECKING:
    from nexusai.application.services.rag import RagService


def create_app(
    settings: Settings | None = None,
    *,
    rag_factory: Callable[[], RagService] | None = None,
    tenant_rag_factory: Callable[[Path], RagService] | None = None,
    account_email_sender: AccountEmailSender | None = None,
) -> FastAPI:
    """Create a configured NexusAI application."""

    config = get_settings() if settings is None else settings
    if config.account_email_enabled != (account_email_sender is not None):
        raise ValueError("Account email requires an explicit enabled sender.")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger = configure_logging(config)

        logger.info(
            "%s %s starting",
            config.app_name,
            config.app_version,
        )

        guard = (
            maintenance_lock(config.data_dir, exclusive=False)
            if config.environment == "production" and config.private_accounts_enabled
            else nullcontext()
        )
        with guard:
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
        docs_url=None if config.environment == "production" else "/docs",
        redoc_url=None if config.environment == "production" else "/redoc",
        openapi_url=None if config.environment == "production" else "/openapi.json",
    )

    if config.tenant_workspaces_enabled and rag_factory is not None:
        raise ValueError("A shared RAG factory cannot be used for tenant workspaces.")
    metrics = OperationsMetrics()
    app.state.operations_metrics = metrics
    app.state.settings = config
    app.state.account_email_sender = account_email_sender
    app.state.rag_runtime = RagRuntime(config, rag_factory)
    app.state.tenant_rag_runtime = TenantRagRuntime(config, tenant_rag_factory)

    register_exception_handlers(app)
    if config.tenant_workspaces_enabled:
        app.add_middleware(TenantWorkspaceMiddleware, settings=config)
    if config.environment == "production":
        app.add_middleware(PrivateDeploymentMiddleware, settings=config)
    app.add_middleware(RequestTracingMiddleware, metrics=metrics)

    app.include_router(health_router)
    app.include_router(intelligence_router)
    app.include_router(streaming_router)
    app.include_router(assistant_router)
    app.include_router(vision_router)
    app.include_router(workspace_router)
    app.include_router(usage_router)
    if config.environment == "production" and config.private_accounts_enabled:
        app.include_router(accounts_router)
    if config.administration_enabled:
        app.include_router(admin_router)

    return app
