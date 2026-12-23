"""Lazy intelligence service initialization."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, cast

from fastapi import Request

from nexusai.api.tenant_workspace import WorkspaceContext, workspace_context
from nexusai.core.config import Settings
from nexusai.domain.interfaces.embedding_model import EmbeddingModel, EmbeddingVector

if TYPE_CHECKING:
    from nexusai.application.services.rag import RagService


class RagRuntime:
    """Maintain a shared application intelligence service."""

    def __init__(
        self,
        settings: Settings,
        factory: Callable[[], RagService] | None = None,
    ) -> None:
        self._settings = settings
        self._factory = factory
        self._service: RagService | None = None
        self._lock = Lock()

    def get(self) -> RagService:
        with self._lock:
            if self._service is None:
                if self._factory is None:
                    from nexusai.bootstrap import create_rag_service

                    database_path = (
                        self._settings.data_dir / "database" / "nexusai.sqlite3"
                    )
                    if self._settings.cloud_enabled:
                        from nexusai.infrastructure.llms.openai_responses import (
                            OpenAIResponsesModel,
                        )

                        self._service = create_rag_service(
                            database_path=database_path,
                            device="cpu",
                            hybrid_retrieval=self._settings.hybrid_retrieval,
                            language_model=OpenAIResponsesModel(
                                model=self._settings.cloud_model,
                            ),
                        )
                    else:
                        self._service = create_rag_service(
                            database_path=database_path,
                            device="cpu",
                            hybrid_retrieval=self._settings.hybrid_retrieval,
                        )
                else:
                    self._service = self._factory()

            return self._service


class _LockedEmbedding:
    """Serialize access to the shared, stateless model, not tenant data."""

    def __init__(self, model: EmbeddingModel) -> None:
        self._model = model
        self._lock = Lock()

    @property
    def dimension(self) -> int:
        return self._model.dimension

    @property
    def model_key(self) -> str:
        return self._model.model_key

    def encode(self, texts: tuple[str, ...]) -> tuple[EmbeddingVector, ...]:
        with self._lock:
            return self._model.encode(texts)


class TenantRagRuntime:
    """Construct per-request repositories; share only the embedding model."""

    def __init__(
        self, settings: Settings, factory: Callable[[Path], RagService] | None = None
    ) -> None:
        self._settings = settings
        self._factory = factory
        self._embedding: _LockedEmbedding | None = None
        self._lock = Lock()

    def get(self, context: WorkspaceContext) -> RagService:
        context.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = context.data_dir / "database" / "nexusai.sqlite3"
        if self._factory is not None:
            return self._factory(path)

        from nexusai.bootstrap import create_rag_service
        from nexusai.infrastructure.embeddings.minilm import MiniLMEmbedder
        from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel

        with self._lock:
            if self._embedding is None:
                self._embedding = _LockedEmbedding(MiniLMEmbedder(device="cpu"))
            embedding = self._embedding

        return create_rag_service(
            database_path=path,
            embedding_model=embedding,
            hybrid_retrieval=self._settings.hybrid_retrieval,
            language_model=(
                OpenAIResponsesModel(model=self._settings.cloud_model)
                if self._settings.cloud_enabled
                else None
            ),
        )


def get_rag_service(request: Request) -> RagService:
    context = workspace_context(request)
    if context is not None:
        tenant_runtime = cast(TenantRagRuntime, request.app.state.tenant_rag_runtime)
        return tenant_runtime.get(context)
    runtime = cast(RagRuntime, request.app.state.rag_runtime)
    return runtime.get()
