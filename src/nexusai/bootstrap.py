"""Application composition root."""

from nexusai.application.services.document_ingestion import (
    DocumentIngestionService,
)
from nexusai.application.services.document_validation import (
    DEFAULT_MAX_DOCUMENT_SIZE,
    DocumentValidator,
)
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
