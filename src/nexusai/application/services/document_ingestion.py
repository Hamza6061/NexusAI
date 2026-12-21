"""Document ingestion orchestration service."""

from dataclasses import dataclass
from time import perf_counter

from nexusai.application.services.document_validation import DocumentValidator
from nexusai.core.exceptions import DocumentProcessingError
from nexusai.domain.entities.document import Document, DocumentFormat
from nexusai.domain.entities.parsed_document import ParsedDocument
from nexusai.domain.interfaces.document_parser import DocumentParser


@dataclass(frozen=True, slots=True)
class IngestionMetrics:
    """Operational metrics for a successful ingestion."""

    source_bytes: int
    page_count: int
    character_count: int
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Extracted document and associated processing metrics."""

    parsed_document: ParsedDocument
    metrics: IngestionMetrics


@dataclass(frozen=True, slots=True)
class DocumentIngestionService:
    """Coordinate document validation and text extraction."""

    validator: DocumentValidator
    text_parser: DocumentParser
    pdf_parser: DocumentParser

    def ingest(
        self,
        filename: str,
        content: bytes,
    ) -> IngestionResult:
        """Validate and extract an incoming document."""

        started = perf_counter()

        document = self.validator.validate(
            filename,
            content,
        )

        return self._extract(document, content, started)

    def extract_validated(
        self,
        document: Document,
        content: bytes,
    ) -> IngestionResult:
        """Extract a document already accepted by the validator."""

        return self._extract(document, content, perf_counter())

    def _extract(
        self,
        document: Document,
        content: bytes,
        started: float,
    ) -> IngestionResult:

        parser = (
            self.pdf_parser
            if document.format == DocumentFormat.PDF
            else self.text_parser
        )

        parsed = parser.parse(document, content)

        if not isinstance(parsed, ParsedDocument) or parsed.document != document:
            raise DocumentProcessingError(
                "The parser returned an invalid document result."
            )

        metrics = IngestionMetrics(
            source_bytes=document.size_bytes,
            page_count=parsed.page_count,
            character_count=parsed.character_count,
            elapsed_ms=(perf_counter() - started) * 1000,
        )

        return IngestionResult(
            parsed_document=parsed,
            metrics=metrics,
        )
