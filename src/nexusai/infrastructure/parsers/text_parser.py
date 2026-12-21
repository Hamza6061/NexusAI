"""Concrete parser for UTF-8 text documents."""

from nexusai.core.exceptions import UnsupportedDocumentError
from nexusai.domain.document_content import (
    decode_text_content,
    verify_document_content,
)
from nexusai.domain.entities.document import Document, DocumentFormat
from nexusai.domain.entities.parsed_document import (
    DocumentPage,
    ParsedDocument,
)


class TextDocumentParser:
    """Extract plain text using the document parser contract."""

    def parse(
        self,
        document: Document,
        content: bytes,
    ) -> ParsedDocument:
        """Verify and extract text as a single logical document page."""

        verify_document_content(document, content)

        if document.format != DocumentFormat.TEXT:
            raise UnsupportedDocumentError(
                "The text parser only supports TXT documents."
            )

        text = decode_text_content(content)

        normalised = text.replace("\r\n", "\n").replace("\r", "\n")

        page = DocumentPage(
            page_number=1,
            text=normalised,
        )

        return ParsedDocument(
            document=document,
            pages=(page,),
        )
