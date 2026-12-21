"""Shared document content verification and decoding."""

from hashlib import sha256
from unicodedata import category

from nexusai.core.exceptions import (
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import Document


def verify_document_content(
    document: Document,
    content: bytes,
) -> None:
    """Require content to match the registered document metadata."""

    if not isinstance(document, Document):
        raise InvalidInputError("Document metadata is invalid.")

    if not isinstance(content, bytes):
        raise InvalidInputError("Document content must be bytes.")

    if len(content) != document.size_bytes:
        raise InvalidInputError("Document content size does not match metadata.")

    if sha256(content).hexdigest() != document.sha256:
        raise InvalidInputError("Document content fingerprint does not match metadata.")


def decode_text_content(content: bytes) -> str:
    """Decode UTF-8 document content and apply text validation rules."""

    if not isinstance(content, bytes):
        raise InvalidInputError("Document content must be bytes.")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UnsupportedDocumentError("Text document is not valid UTF-8.") from error

    if not text.strip():
        raise InvalidInputError("Text document has no meaningful content.")

    if text.lstrip().startswith("%PDF-"):
        raise UnsupportedDocumentError(
            "PDF content cannot be submitted as a text document."
        )

    if any(
        category(character) == "Cc" and character not in "\t\r\n" for character in text
    ):
        raise InvalidInputError("Text document contains prohibited control characters.")

    return text
