"""Unit tests for document domain entities."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from nexusai.core.exceptions import (
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import Document, DocumentFormat


@pytest.fixture
def document():
    return Document.from_bytes("example.txt", b"hello")


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("report.pdf", DocumentFormat.PDF),
        ("REPORT.PDF", DocumentFormat.PDF),
        ("notes.txt", DocumentFormat.TEXT),
        ("NOTES.TXT", DocumentFormat.TEXT),
        ("annual report.pdf", DocumentFormat.PDF),
        ("report.v1.txt", DocumentFormat.TEXT),
    ],
)
def test_supported_formats(filename, expected):
    assert DocumentFormat.from_filename(filename) == expected


@pytest.mark.parametrize(
    "filename",
    [
        "report.docx",
        "image.png",
        "archive.zip",
        "report",
        "report.",
        ".pdf",
    ],
)
def test_unsupported_formats(filename):
    with pytest.raises(UnsupportedDocumentError):
        DocumentFormat.from_filename(filename)


@pytest.mark.parametrize(
    "filename",
    [
        None,
        123,
        "",
        " ",
        " report.pdf",
        "report.pdf ",
        ".",
        "..",
        "../report.pdf",
        "/tmp/report.pdf",
        r"folder\report.pdf",
        "C:report.pdf",
        "bad\x00.pdf",
        "bad\n.pdf",
    ],
)
def test_invalid_filenames(filename):
    with pytest.raises(InvalidInputError):
        DocumentFormat.from_filename(filename)


def test_document_creation(document):
    assert document.filename == "example.txt"
    assert document.format == DocumentFormat.TEXT
    assert document.size_bytes == 5
    assert isinstance(document.document_id, UUID)
    assert document.document_id.version == 4
    assert document.created_at.tzinfo == UTC


def test_pdf_document_metadata():
    document = Document.from_bytes(
        "report.pdf",
        b"%PDF-1.7",
    )

    assert document.format == DocumentFormat.PDF


def test_document_fingerprint(document):
    assert document.sha256 == (
        "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )


def test_identical_content_fingerprint():
    first = Document.from_bytes("first.txt", b"hello")
    second = Document.from_bytes("second.txt", b"hello")

    assert first.sha256 == second.sha256
    assert first.document_id != second.document_id


def test_different_content_fingerprint():
    first = Document.from_bytes("first.txt", b"hello")
    second = Document.from_bytes("second.txt", b"world")

    assert first.sha256 != second.sha256


def test_unique_document_identifiers():
    documents = [Document.from_bytes("example.txt", b"hello") for _ in range(10)]

    identifiers = {item.document_id for item in documents}

    assert len(identifiers) == 10


def test_immutable_document(document):
    with pytest.raises(FrozenInstanceError):
        document.filename = "modified.txt"


def test_existing_document_identifier(document):
    identifier = uuid4()

    restored = replace(document, document_id=identifier)

    assert restored.document_id == identifier


def test_invalid_document_identifier(document):
    with pytest.raises(InvalidInputError):
        replace(document, document_id="invalid")


@pytest.mark.parametrize(
    "size",
    [0, -1, True, False, 1.5, None],
)
def test_invalid_document_size(document, size):
    with pytest.raises(InvalidInputError):
        replace(document, size_bytes=size)


@pytest.mark.parametrize(
    "fingerprint",
    [
        None,
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "A" * 64,
    ],
)
def test_invalid_fingerprint(document, fingerprint):
    with pytest.raises(InvalidInputError):
        replace(document, sha256=fingerprint)


@pytest.mark.parametrize(
    "timestamp",
    [
        None,
        "invalid",
        datetime(2026, 12, 21),
    ],
)
def test_invalid_timestamp(document, timestamp):
    with pytest.raises(InvalidInputError):
        replace(document, created_at=timestamp)


def test_timestamp_normalisation(document):
    offset = timezone(timedelta(hours=2))

    timestamp = datetime(2026, 12, 21, 12, 0, tzinfo=offset)

    restored = replace(document, created_at=timestamp)

    assert restored.created_at == datetime(2026, 12, 21, 10, 0, tzinfo=UTC)

    assert restored.created_at.tzinfo == UTC


def test_empty_document():
    with pytest.raises(InvalidInputError):
        Document.from_bytes("example.txt", b"")


@pytest.mark.parametrize(
    "content",
    [None, "hello", bytearray(b"hello"), 123],
)
def test_invalid_document_content(content):
    with pytest.raises(InvalidInputError):
        Document.from_bytes("example.txt", content)
