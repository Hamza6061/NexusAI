"""Abstraction for document text extraction."""

from typing import Protocol

from nexusai.domain.entities.document import Document
from nexusai.domain.entities.parsed_document import ParsedDocument


class DocumentParser(Protocol):
    """Contract implemented by supported document parsers."""

    def parse(
        self,
        document: Document,
        content: bytes,
    ) -> ParsedDocument:
        """Extract ordered pages from validated document content."""
        ...
