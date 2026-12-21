"""Domain entities for extracted document content."""

from dataclasses import dataclass, field

from nexusai.core.exceptions import (
    DocumentProcessingError,
    InvalidInputError,
)
from nexusai.domain.entities.document import Document, DocumentFormat


@dataclass(frozen=True, slots=True)
class DocumentPage:
    """Text extracted from a single document page."""

    page_number: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        """Validate page metadata."""

        if (
            isinstance(self.page_number, bool)
            or not isinstance(self.page_number, int)
            or self.page_number <= 0
        ):
            raise InvalidInputError("Page number must be a positive integer.")

        if not isinstance(self.text, str):
            raise InvalidInputError("Extracted page content must be a string.")

    @property
    def has_text(self) -> bool:
        """Indicate whether the page contains non-whitespace text."""

        return bool(self.text.strip())

    @property
    def character_count(self) -> int:
        """Return the number of extracted characters."""

        return len(self.text)


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """A document and its extracted, ordered page content."""

    document: Document
    pages: tuple[DocumentPage, ...] = field(repr=False)

    def __post_init__(self) -> None:
        """Validate the extracted document structure."""

        if not isinstance(self.document, Document):
            raise InvalidInputError("Document metadata is invalid.")

        if not isinstance(self.pages, tuple):
            raise InvalidInputError(
                "Document pages must be stored in an immutable tuple."
            )

        if not self.pages:
            raise DocumentProcessingError("The document contains no pages.")

        for expected_number, page in enumerate(self.pages, start=1):
            if not isinstance(page, DocumentPage):
                raise InvalidInputError("Invalid document page.")

            if page.page_number != expected_number:
                raise InvalidInputError(
                    "Document pages must be sequential and ordered."
                )

        if self.document.format == DocumentFormat.TEXT and len(self.pages) != 1:
            raise InvalidInputError("Text documents must contain one logical page.")

        if not any(page.has_text for page in self.pages):
            raise DocumentProcessingError("The document contains no extractable text.")

    @property
    def page_count(self) -> int:
        """Return the total number of pages."""

        return len(self.pages)

    @property
    def character_count(self) -> int:
        """Return total extracted characters, excluding separators."""

        return sum(page.character_count for page in self.pages)

    @property
    def text(self) -> str:
        """Combine extracted page content in document order."""

        return "\n\n".join(page.text for page in self.pages)
