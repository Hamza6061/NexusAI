"""Tests for document ingestion orchestration."""

from dataclasses import FrozenInstanceError

import pytest

from nexusai.application.services.document_ingestion import (
    DocumentIngestionService,
    IngestionMetrics,
    IngestionResult,
)
from nexusai.application.services.document_validation import (
    DocumentValidator,
)
from nexusai.bootstrap import create_document_ingestion_service
from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentProcessingError,
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import Document, DocumentFormat
from nexusai.domain.entities.parsed_document import (
    DocumentPage,
    ParsedDocument,
)
from nexusai.infrastructure.parsers.pdf_parser import PdfDocumentParser
from nexusai.infrastructure.parsers.text_parser import TextDocumentParser


class RecordingParser:
    """Test implementation of the document parser contract."""

    def __init__(self, label):
        self.label = label
        self.calls = []

    def parse(self, document, content):
        self.calls.append((document, content))

        return ParsedDocument(
            document=document,
            pages=(
                DocumentPage(
                    page_number=1,
                    text=self.label,
                ),
            ),
        )


@pytest.fixture
def dependencies():
    text_parser = RecordingParser("TXT extracted")
    pdf_parser = RecordingParser("PDF extracted")

    service = DocumentIngestionService(
        validator=DocumentValidator(),
        text_parser=text_parser,
        pdf_parser=pdf_parser,
    )

    return service, text_parser, pdf_parser


def test_real_text_ingestion():
    service = create_document_ingestion_service()
    content = b"NexusAI Document Intelligence"

    result = service.ingest("research.txt", content)

    assert isinstance(result, IngestionResult)
    assert result.parsed_document.text == content.decode()
    assert result.parsed_document.document.format == DocumentFormat.TEXT
    assert result.metrics.source_bytes == len(content)
    assert result.metrics.page_count == 1
    assert result.metrics.character_count == len(content)
    assert result.metrics.elapsed_ms >= 0


@pytest.mark.parametrize(
    "filename",
    ["notes.txt", "notes.TXT", "notes.Txt"],
)
def test_text_parser_selection(dependencies, filename):
    service, text_parser, pdf_parser = dependencies

    content = b"Valid text content"
    result = service.ingest(filename, content)

    assert result.parsed_document.text == "TXT extracted"
    assert len(text_parser.calls) == 1
    assert not pdf_parser.calls
    assert text_parser.calls[0][1] is content


@pytest.mark.parametrize(
    "filename",
    ["research.pdf", "research.PDF", "research.Pdf"],
)
def test_pdf_parser_selection(dependencies, filename):
    service, text_parser, pdf_parser = dependencies

    content = b"%PDF-1.7\n%%EOF\n"

    result = service.ingest(filename, content)

    assert result.parsed_document.text == "PDF extracted"
    assert len(pdf_parser.calls) == 1
    assert not text_parser.calls


@pytest.mark.parametrize(
    ("filename", "content", "exception_type"),
    [
        ("notes.txt", b"", InvalidInputError),
        ("notes.exe", b"hello", UnsupportedDocumentError),
        ("../notes.txt", b"hello", InvalidInputError),
        ("notes.pdf", b"invalid", UnsupportedDocumentError),
        ("notes.txt", b"\xff", UnsupportedDocumentError),
    ],
)
def test_validation_precedes_extraction(
    dependencies,
    filename,
    content,
    exception_type,
):
    service, text_parser, pdf_parser = dependencies

    with pytest.raises(exception_type):
        service.ingest(filename, content)

    assert not text_parser.calls
    assert not pdf_parser.calls


def test_configured_document_size():
    service = create_document_ingestion_service(
        max_document_size=5,
    )

    with pytest.raises(InvalidInputError):
        service.ingest("notes.txt", b"Too large")


def test_exact_document_size():
    service = create_document_ingestion_service(
        max_document_size=5,
    )

    result = service.ingest("notes.txt", b"Hello")

    assert result.metrics.source_bytes == 5


def test_parser_failure_propagation(
    dependencies,
    monkeypatch,
):
    service, text_parser, _ = dependencies

    original_error = DocumentProcessingError("Synthetic extraction failure")

    def fail(document, content):
        raise original_error

    monkeypatch.setattr(text_parser, "parse", fail)

    with pytest.raises(DocumentProcessingError) as caught:
        service.ingest("notes.txt", b"hello")

    assert caught.value is original_error


def test_invalid_parser_output(
    dependencies,
    monkeypatch,
):
    service, text_parser, _ = dependencies

    monkeypatch.setattr(
        text_parser,
        "parse",
        lambda document, content: None,
    )

    with pytest.raises(DocumentProcessingError):
        service.ingest("notes.txt", b"hello")


def test_incorrect_document_identity(
    dependencies,
    monkeypatch,
):
    service, text_parser, _ = dependencies

    different_document = Document.from_bytes(
        "different.txt",
        b"Different document",
    )

    incorrect_result = ParsedDocument(
        document=different_document,
        pages=(DocumentPage(1, "Different document"),),
    )

    monkeypatch.setattr(
        text_parser,
        "parse",
        lambda document, content: incorrect_result,
    )

    with pytest.raises(DocumentProcessingError):
        service.ingest("notes.txt", b"hello")


def test_ingestion_metrics():
    service = create_document_ingestion_service()

    result = service.ingest(
        "notes.txt",
        "你好，NexusAI".encode(),
    )

    assert isinstance(result.metrics, IngestionMetrics)

    assert result.metrics.source_bytes == len("你好，NexusAI".encode())

    assert result.metrics.character_count == len("你好，NexusAI")


def test_metrics_immutability():
    service = create_document_ingestion_service()
    result = service.ingest("notes.txt", b"hello")

    with pytest.raises(FrozenInstanceError):
        result.metrics.page_count = 99


def test_result_immutability():
    service = create_document_ingestion_service()
    result = service.ingest("notes.txt", b"hello")

    with pytest.raises(FrozenInstanceError):
        result.metrics = None


def test_service_immutability():
    service = create_document_ingestion_service()

    with pytest.raises(FrozenInstanceError):
        service.text_parser = None


def test_default_dependencies():
    service = create_document_ingestion_service()

    assert isinstance(service.validator, DocumentValidator)
    assert isinstance(service.text_parser, TextDocumentParser)
    assert isinstance(service.pdf_parser, PdfDocumentParser)


def test_custom_pdf_limits():
    service = create_document_ingestion_service(
        max_pdf_pages=10,
        max_pdf_characters=1000,
    )

    assert service.pdf_parser.max_pages == 10
    assert service.pdf_parser.max_characters == 1000


@pytest.mark.parametrize(
    "configuration",
    [
        {"max_document_size": 0},
        {"max_pdf_pages": 0},
        {"max_pdf_characters": 0},
    ],
)
def test_invalid_configuration(configuration):
    with pytest.raises(ConfigurationError):
        create_document_ingestion_service(**configuration)


def test_corrupted_pdf_ingestion():
    service = create_document_ingestion_service()

    with pytest.raises(DocumentProcessingError):
        service.ingest(
            "corrupted.pdf",
            b"%PDF-1.7\n%%EOF\n",
        )


def test_private_content_not_in_result_repr():
    service = create_document_ingestion_service()

    result = service.ingest(
        "notes.txt",
        b"PRIVATE_DOCUMENT_CONTENT",
    )

    assert "PRIVATE_DOCUMENT_CONTENT" not in repr(result)


def test_repeated_ingestion():
    service = create_document_ingestion_service()

    first = service.ingest("notes.txt", b"hello")
    second = service.ingest("notes.txt", b"hello")

    assert (
        first.parsed_document.document.document_id
        != second.parsed_document.document.document_id
    )

    assert (
        first.parsed_document.document.sha256 == second.parsed_document.document.sha256
    )
