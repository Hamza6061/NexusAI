"""Lazy intelligence service initialization."""

from __future__ import annotations

from collections.abc import Callable
from threading import Lock
from typing import TYPE_CHECKING, cast

from fastapi import Request

from nexusai.core.config import Settings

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


def get_rag_service(request: Request) -> RagService:
    runtime = cast(RagRuntime, request.app.state.rag_runtime)
    return runtime.get()
