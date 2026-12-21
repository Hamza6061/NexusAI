"""Unit tests for preliminary document validation."""

from hashlib import sha256

import pytest

from nexusai.application.services.document_validation import (
    DEFAULT_MAX_DOCUMENT_SIZE,
    DocumentValidator,
)
from nexusai.core.exceptions import (
    ConfigurationError,
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import DocumentFormat


@pytest.fixture
def validator():
    return DocumentValidator()


def test_default_size_limit(validator):
    assert validator.max_size_bytes == 20 * 1024 * 1024
    assert validator.max_size_bytes == DEFAULT_MAX_DOCUMENT_SIZE


@pytest.mark.parametrize(
    "size",
    [0, -1, True, False, 1.5, None, "invalid"],
)
def test_invalid_size_configuration(size):
    with pytest.raises(ConfigurationError):
        DocumentValidator(max_size_bytes=size)


@pytest.mark.parametrize(
    "content",
    [
        b"Hello NexusAI",
        b"Bonjour, comment allez-vous?",
        b"Sannu, ya kake?",
        "你好，人工智能".encode(),
        "مرحباً بالعالم".encode(),
        b"\xef\xbb\xbfHello",
        b"First line\r\nSecond line\tValue",
    ],
)
def test_valid_text_documents(validator, content):
    document = validator.validate("notes.txt", content)

    assert document.format == DocumentFormat.TEXT
    assert document.size_bytes == len(content)
    assert document.sha256 == sha256(content).hexdigest()


@pytest.mark.parametrize(
    "header",
    [
        b"%PDF-1.0\n",
        b"%PDF-1.4\n",
        b"%PDF-1.7\r\n",
        b"%PDF-2.0\r",
    ],
)
def test_valid_pdf_envelope(validator, header):
    content = header + b"%%EOF\n"

    document = validator.validate("report.pdf", content)

    assert document.format == DocumentFormat.PDF
    assert document.size_bytes == len(content)


@pytest.mark.parametrize(
    "content",
    [
        b"Not a PDF",
        b"%PDF-9.0\n%%EOF",
        b"%PDF-1.8\n%%EOF",
        b"%PDF-2.1\n%%EOF",
        b"%PDF-1.7%%EOF",
        b"prefix%PDF-1.7\n%%EOF",
    ],
)
def test_invalid_pdf_header(validator, content):
    with pytest.raises(UnsupportedDocumentError):
        validator.validate("report.pdf", content)


@pytest.mark.parametrize(
    "content",
    [
        b"%PDF-1.7\n",
        b"%PDF-1.7\nMissing marker",
        b"%PDF-1.7\n%%EOF\nUnexpected content",
    ],
)
def test_invalid_pdf_end_marker(validator, content):
    with pytest.raises(InvalidInputError):
        validator.validate("report.pdf", content)


def test_pdf_trailing_whitespace(validator):
    content = b"%PDF-1.7\n%%EOF\r\n\t "

    document = validator.validate("report.pdf", content)

    assert document.format == DocumentFormat.PDF


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b" ",
        b"\n\r\t",
        b"\xef\xbb\xbf",
        b"\xef\xbb\xbf  \n",
    ],
)
def test_empty_text_document(validator, content):
    with pytest.raises(InvalidInputError):
        validator.validate("empty.txt", content)


@pytest.mark.parametrize(
    "content",
    [
        b"\xff",
        b"\xff\xfe",
        b"\xc3\x28",
        b"\x80",
    ],
)
def test_invalid_utf8(validator, content):
    with pytest.raises(UnsupportedDocumentError):
        validator.validate("binary.txt", content)


@pytest.mark.parametrize(
    "content",
    [
        b"hello\x00world",
        b"hello\x01world",
        b"hello\x1bworld",
        b"hello\x7fworld",
        "hello\u0085world".encode("utf-8"),
    ],
)
def test_prohibited_control_characters(validator, content):
    with pytest.raises(InvalidInputError):
        validator.validate("notes.txt", content)


@pytest.mark.parametrize(
    "content",
    [
        b"%PDF-1.7\n%%EOF",
        b"  %PDF-1.7\n%%EOF",
        b"\xef\xbb\xbf%PDF-1.7\n%%EOF",
    ],
)
def test_pdf_disguised_as_text(validator, content):
    with pytest.raises(UnsupportedDocumentError):
        validator.validate("disguised.txt", content)


def test_exact_size_limit():
    validator = DocumentValidator(max_size_bytes=5)

    document = validator.validate("notes.txt", b"hello")

    assert document.size_bytes == 5


def test_size_limit_exceeded():
    validator = DocumentValidator(max_size_bytes=5)

    with pytest.raises(InvalidInputError):
        validator.validate("notes.txt", b"hello!")


def test_maximum_filename_length(validator):
    filename = "a" * 251 + ".txt"

    document = validator.validate(filename, b"hello")

    assert len(document.filename.encode("utf-8")) == 255


@pytest.mark.parametrize(
    "filename",
    [
        "a" * 252 + ".txt",
        "é" * 126 + ".txt",
    ],
)
def test_filename_too_long(validator, filename):
    with pytest.raises(InvalidInputError):
        validator.validate(filename, b"hello")


@pytest.mark.parametrize(
    "filename",
    [
        "../notes.txt",
        "/tmp/notes.txt",
        r"folder\notes.txt",
        "",
    ],
)
def test_unsafe_filename(validator, filename):
    with pytest.raises(InvalidInputError):
        validator.validate(filename, b"hello")


@pytest.mark.parametrize(
    "filename",
    ["app.exe", "archive.zip", "notes.docx"],
)
def test_unsupported_filename(validator, filename):
    with pytest.raises(UnsupportedDocumentError):
        validator.validate(filename, b"hello")


@pytest.mark.parametrize(
    "content",
    [None, "hello", 123, bytearray(b"hello")],
)
def test_invalid_content_type(validator, content):
    with pytest.raises(InvalidInputError):
        validator.validate("notes.txt", content)


def test_sensitive_content_not_exposed(validator):
    with pytest.raises(InvalidInputError) as captured:
        validator.validate(
            "notes.txt",
            b"PRIVATE_DOCUMENT_CONTENT\x00",
        )

    response = captured.value.to_public_dict()

    assert "PRIVATE_DOCUMENT_CONTENT" not in str(response)
    assert response["code"] == "invalid_input"
