"""Immutable document chunks with source provenance."""

from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID, uuid5

from nexusai.core.exceptions import InvalidInputError


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    """A searchable text segment linked to its original page."""

    document_id: UUID
    page_number: int
    chunk_number: int
    start_offset: int
    text: str = field(repr=False)

    sha256: str = field(init=False)
    chunk_id: UUID = field(init=False)

    def __post_init__(self) -> None:
        """Validate the chunk and generate reproducible identifiers."""

        if not isinstance(self.document_id, UUID):
            raise InvalidInputError("Invalid chunk document identifier.")

        for number in (self.page_number, self.chunk_number):
            if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
                raise InvalidInputError(
                    "Page and chunk numbers must be positive integers."
                )

        if (
            isinstance(self.start_offset, bool)
            or not isinstance(self.start_offset, int)
            or self.start_offset < 0
        ):
            raise InvalidInputError("Invalid chunk start offset.")

        if not isinstance(self.text, str) or not self.text.strip():
            raise InvalidInputError("Chunk text must contain meaningful content.")

        try:
            digest = sha256(self.text.encode()).hexdigest()
        except UnicodeEncodeError as error:
            raise InvalidInputError("Chunk contains invalid Unicode text.") from error

        identity = f"{self.page_number}:{self.start_offset}:{self.end_offset}:{digest}"

        object.__setattr__(self, "sha256", digest)

        object.__setattr__(
            self,
            "chunk_id",
            uuid5(self.document_id, identity),
        )

    @property
    def end_offset(self) -> int:
        """Return the exclusive page-relative ending offset."""

        return self.start_offset + len(self.text)

    @property
    def character_count(self) -> int:
        """Return the number of characters in the chunk."""

        return len(self.text)
