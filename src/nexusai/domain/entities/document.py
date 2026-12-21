"""Core document entities and metadata validation."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import PurePosixPath
from re import fullmatch
from typing import Self
from uuid import UUID, uuid4

from nexusai.core.exceptions import InvalidInputError, UnsupportedDocumentError


class DocumentFormat(StrEnum):
    """Supported document formats."""

    PDF = "pdf"
    TEXT = "txt"

    @classmethod
    def from_filename(cls, filename: str) -> Self:
        """Validate a filename and identify its supported format."""

        if (
            not isinstance(filename, str)
            or not filename
            or filename != filename.strip()
        ):
            raise InvalidInputError("Invalid document filename.")

        if (
            filename in {".", ".."}
            or "/" in filename
            or "\\" in filename
            or ":" in filename
            or not filename.isprintable()
        ):
            raise InvalidInputError("Unsafe document filename.")

        suffix = PurePosixPath(filename).suffix.lower()

        if suffix == ".pdf":
            return cls.PDF

        if suffix == ".txt":
            return cls.TEXT

        raise UnsupportedDocumentError("Unsupported filename extension.")


@dataclass(frozen=True, slots=True)
class Document:
    """Immutable metadata describing a registered document."""

    filename: str
    size_bytes: int
    sha256: str

    document_id: UUID = field(default_factory=uuid4)

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        """Enforce document metadata invariants."""

        DocumentFormat.from_filename(self.filename)

        if not isinstance(self.document_id, UUID):
            raise InvalidInputError("Invalid document identifier.")

        if (
            isinstance(self.size_bytes, bool)
            or not isinstance(self.size_bytes, int)
            or self.size_bytes <= 0
        ):
            raise InvalidInputError("Document size must be a positive integer.")

        if (
            not isinstance(self.sha256, str)
            or fullmatch(r"[0-9a-f]{64}", self.sha256) is None
        ):
            raise InvalidInputError("Invalid SHA-256 fingerprint.")

        if (
            not isinstance(self.created_at, datetime)
            or self.created_at.utcoffset() is None
        ):
            raise InvalidInputError("Document timestamp must be timezone-aware.")

        object.__setattr__(
            self,
            "created_at",
            self.created_at.astimezone(UTC),
        )

    @property
    def format(self) -> DocumentFormat:
        """Return the format derived from the document filename."""

        return DocumentFormat.from_filename(self.filename)

    @classmethod
    def from_bytes(cls, filename: str, content: bytes) -> Self:
        """Construct document metadata from available binary content."""

        if not isinstance(content, bytes):
            raise InvalidInputError("Document content must be bytes.")

        return cls(
            filename=filename,
            size_bytes=len(content),
            sha256=sha256(content).hexdigest(),
        )
