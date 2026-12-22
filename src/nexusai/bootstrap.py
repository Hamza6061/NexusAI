"""Application composition root."""

from pathlib import Path

from nexusai.application.services.document_embedding import DocumentEmbeddingService
from nexusai.application.services.document_ingestion import (
    DocumentIngestionService,
)
from nexusai.application.services.document_intelligence import (
    DocumentIntelligenceService,
)
from nexusai.application.services.document_validation import (
    DEFAULT_MAX_DOCUMENT_SIZE,
    DocumentValidator,
)
from nexusai.application.services.grounded_context import (
    ContextPolicy,
    GroundedContextBuilder,
)
from nexusai.application.services.rag import RagService
from nexusai.application.services.text_chunking import TextChunker
from nexusai.domain.interfaces.embedding_model import EmbeddingModel
from nexusai.domain.interfaces.language_model import LanguageModel
from nexusai.infrastructure.parsers.pdf_parser import (
    DEFAULT_MAX_PDF_CHARACTERS,
    DEFAULT_MAX_PDF_PAGES,
    PdfDocumentParser,
)
from nexusai.infrastructure.parsers.text_parser import TextDocumentParser


def create_document_ingestion_service(
    *,
    max_document_size: int = DEFAULT_MAX_DOCUMENT_SIZE,
    max_pdf_pages: int = DEFAULT_MAX_PDF_PAGES,
    max_pdf_characters: int = DEFAULT_MAX_PDF_CHARACTERS,
) -> DocumentIngestionService:
    """Assemble the document ingestion dependencies."""

    return DocumentIngestionService(
        validator=DocumentValidator(
            max_size_bytes=max_document_size,
        ),
        text_parser=TextDocumentParser(),
        pdf_parser=PdfDocumentParser(
            max_pages=max_pdf_pages,
            max_characters=max_pdf_characters,
        ),
    )


def create_document_intelligence_service(
    database_path: Path = Path("data/database/nexusai.sqlite3"),
    *,
    model: EmbeddingModel | None = None,
    device: str = "cpu",
    model_directory: Path | None = None,
    lock_path: Path = Path("configs/embedding-model-lock.json"),
    chunk_size: int = 600,
    chunk_overlap: int = 100,
    hybrid_retrieval: bool = False,
) -> DocumentIntelligenceService:
    """Assemble the persistent document intelligence pipeline."""

    from nexusai.infrastructure.embeddings.minilm import MiniLMEmbedder
    from nexusai.infrastructure.repositories.knowledge_store import (
        SQLiteKnowledgeStore,
    )

    if model is None:
        model = MiniLMEmbedder(
            model_directory=model_directory,
            lock_path=lock_path,
            device=device,
        )

    return DocumentIntelligenceService(
        ingestion=create_document_ingestion_service(),
        chunker=TextChunker(
            max_characters=chunk_size,
            overlap_characters=chunk_overlap,
        ),
        embedding=DocumentEmbeddingService(model=model),
        hybrid_retrieval=hybrid_retrieval,
        repository=SQLiteKnowledgeStore(
            database_path,
            model_key=model.model_key,
            dimension=model.dimension,
        ),
    )


def create_rag_service(
    database_path: Path = Path("data/database/nexusai.sqlite3"),
    *,
    embedding_model: EmbeddingModel | None = None,
    language_model: LanguageModel | None = None,
    device: str = "cpu",
    generation_lock_path: Path = Path("configs/generation-model-lock.json"),
    context_policy: ContextPolicy | None = None,
    hybrid_retrieval: bool = False,
) -> RagService:
    """Assemble persistent retrieval and local generation."""

    if language_model is None:
        from nexusai.infrastructure.llms.ollama import (
            OllamaLanguageModel,
        )

        language_model = OllamaLanguageModel(
            lock_path=generation_lock_path,
        )

    return RagService(
        knowledge=create_document_intelligence_service(
            database_path=database_path,
            model=embedding_model,
            device=device,
            hybrid_retrieval=hybrid_retrieval,
        ),
        context_builder=GroundedContextBuilder(
            policy=(
                context_policy
                if context_policy is not None
                else ContextPolicy(
                    max_user_prompt_characters=5800,
                )
            ),
        ),
        model=language_model,
    )
