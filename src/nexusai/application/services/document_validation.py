"""Preliminary validation of incoming documents."""

from dataclasses import dataclass
from re import match
from unicodedata import category

from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import Document, DocumentFormat

DEFAULT_MAX_DOCUMENT_SIZE = 20 * 1024 * 1024
MAX_FILENAME_BYTES = 255


@dataclass(frozen=True, slots=True)
class DocumentValidator:
    """Apply document validation policy before parsing and storage."""

    max_size_bytes: int = DEFAULT_MAX_DOCUMENT_SIZE

    def __post_init__(self) -> None:
        """Validate the configured size restriction."""

        if (
            isinstance(self.max_size_bytes, bool)
            or not isinstance(self.max_size_bytes, int)
            or self.max_size_bytes <= 0
        ):
            raise ConfigurationError(
                "Maximum document size must be a positive integer."
            )

    def validate(self, filename: str, content: bytes) -> Document:
        """Validate document input and construct immutable metadata."""

        document_format = DocumentFormat.from_filename(filename)

        if len(filename.encode("utf-8")) > MAX_FILENAME_BYTES:
            raise InvalidInputError("Document filename is too long.")

        if not isinstance(content, bytes):
            raise InvalidInputError("Document content must be bytes.")

        if not content:
            raise InvalidInputError("Document content is empty.")

        if len(content) > self.max_size_bytes:
            raise InvalidInputError("Document exceeds the configured size limit.")

        if document_format == DocumentFormat.PDF:
            self._validate_pdf(content)
        else:
            self._validate_text(content)

        return Document.from_bytes(filename, content)

    @staticmethod
    def _validate_pdf(content: bytes) -> None:
        """Check the expected PDF envelope before structural parsing."""

        if (
            match(
                rb"%PDF-(?:1\.[0-7]|2\.0)(?:\r\n|\r|\n)",
                content,
            )
            is None
        ):
            raise UnsupportedDocumentError(
                "The document does not have a supported PDF header."
            )

        if not content.rstrip(b"\t\n\f\r ").endswith(b"%%EOF"):
            raise InvalidInputError("The PDF end-of-file marker is missing.")

    @staticmethod
    def _validate_text(content: bytes) -> None:
        """Require readable UTF-8 text without prohibited controls."""

        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise UnsupportedDocumentError(
                "Text document is not valid UTF-8."
            ) from error

        if not text.strip():
            raise InvalidInputError("Text document has no meaningful content.")

        if text.lstrip().startswith("%PDF-"):
            raise UnsupportedDocumentError(
                "PDF content cannot be submitted as a text document."
            )

        if any(
            category(character) == "Cc" and character not in "\t\r\n"
            for character in text
        ):
            raise InvalidInputError(
                "Text document contains prohibited control characters."
            )
