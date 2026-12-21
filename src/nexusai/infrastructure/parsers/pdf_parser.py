"""Concrete parser for PDF documents."""

from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader

from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentProcessingError,
    UnsupportedDocumentError,
)
from nexusai.domain.document_content import verify_document_content
from nexusai.domain.entities.document import Document, DocumentFormat
from nexusai.domain.entities.parsed_document import (
    DocumentPage,
    ParsedDocument,
)

DEFAULT_MAX_PDF_PAGES = 300
DEFAULT_MAX_PDF_CHARACTERS = 2_000_000


@dataclass(frozen=True, slots=True)
class PdfDocumentParser:
    """Extract ordered text pages from PDF documents."""

    max_pages: int = DEFAULT_MAX_PDF_PAGES
    max_characters: int = DEFAULT_MAX_PDF_CHARACTERS

    def __post_init__(self) -> None:
        """Validate PDF extraction limits."""

        for limit in (self.max_pages, self.max_characters):
            if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
                raise ConfigurationError(
                    "PDF extraction limits must be positive integers."
                )

    def parse(
        self,
        document: Document,
        content: bytes,
    ) -> ParsedDocument:
        """Verify document integrity and extract PDF text."""

        verify_document_content(document, content)

        if document.format != DocumentFormat.PDF:
            raise UnsupportedDocumentError(
                "The PDF parser only supports PDF documents."
            )

        pages: list[DocumentPage] = []
        total_characters = 0

        try:
            with BytesIO(content) as stream:
                reader = PdfReader(stream, strict=True)

                if reader.is_encrypted:
                    raise DocumentProcessingError(
                        "Encrypted PDF documents are not supported."
                    )

                if len(reader.pages) > self.max_pages:
                    raise DocumentProcessingError(
                        "PDF exceeds the configured page limit."
                    )

                for number, page in enumerate(
                    reader.pages,
                    start=1,
                ):
                    text = page.extract_text()

                    normalised = text.replace("\r\n", "\n").replace("\r", "\n")

                    total_characters += len(normalised)

                    if total_characters > self.max_characters:
                        raise DocumentProcessingError(
                            "PDF exceeds the extracted character limit."
                        )

                    pages.append(
                        DocumentPage(
                            page_number=number,
                            text=normalised,
                        )
                    )

        except DocumentProcessingError:
            raise

        except Exception as error:
            raise DocumentProcessingError("PDF text extraction failed.") from error

        return ParsedDocument(
            document=document,
            pages=tuple(pages),
        )
