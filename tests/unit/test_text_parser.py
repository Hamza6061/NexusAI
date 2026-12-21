"""Unit tests for the concrete text document parser."""

import pytest

from nexusai.application.services.document_validation import (
    DocumentValidator,
)
from nexusai.core.exceptions import (
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.document_content import (
    decode_text_content,
    verify_document_content,
)
from nexusai.domain.entities.document import Document
from nexusai.domain.interfaces.document_parser import DocumentParser
from nexusai.infrastructure.parsers.text_parser import TextDocumentParser


@pytest.fixture
def parser():
    return TextDocumentParser()


@pytest.fixture
def validator():
    return DocumentValidator()


def test_actual_text_file(parser, validator, tmp_path):
    original = "NexusAI\nDocument intelligence."

    path = tmp_path / "example.txt"
    path.write_text(original, encoding="utf-8")

    content = path.read_bytes()
    document = validator.validate(path.name, content)

    result = parser.parse(document, content)

    assert result.document is document
    assert result.text == original
    assert result.page_count == 1
    assert result.pages[0].page_number == 1
    assert result.character_count == len(original)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"hello", "hello"),
        (b"\xef\xbb\xbfhello", "hello"),
        (b"first\r\nsecond", "first\nsecond"),
        (b"first\rsecond", "first\nsecond"),
        (b"first\nsecond", "first\nsecond"),
        (b"  hello  ", "  hello  "),
        (b"hello\tworld", "hello\tworld"),
        (
            "Sannu! 你好，مرحباً".encode(),
            "Sannu! 你好，مرحباً",
        ),
    ],
)
def test_text_extraction(parser, validator, content, expected):
    document = validator.validate("notes.txt", content)

    result = parser.parse(document, content)

    assert result.text == expected
    assert result.character_count == len(expected)
    assert result.document.size_bytes == len(content)
    assert result.page_count == 1


def test_parser_contract(validator):
    parser: DocumentParser = TextDocumentParser()

    content = b"Interface verification"

    document = validator.validate("notes.txt", content)

    result = parser.parse(document, content)

    assert result.text == "Interface verification"


def test_matching_document_content():
    content = b"hello"

    document = Document.from_bytes("notes.txt", content)

    verify_document_content(document, content)


def test_invalid_metadata(parser):
    with pytest.raises(InvalidInputError):
        parser.parse(None, b"hello")


@pytest.mark.parametrize(
    "content",
    [None, "hello", bytearray(b"hello"), 123],
)
def test_invalid_content_type(parser, content):
    document = Document.from_bytes("notes.txt", b"hello")

    with pytest.raises(InvalidInputError):
        parser.parse(document, content)


def test_modified_content_size(parser):
    document = Document.from_bytes("notes.txt", b"hello")

    with pytest.raises(
        InvalidInputError,
        match="size does not match",
    ):
        parser.parse(document, b"modified content")


def test_modified_content_same_size(parser):
    document = Document.from_bytes("notes.txt", b"hello")

    with pytest.raises(
        InvalidInputError,
        match="fingerprint does not match",
    ):
        parser.parse(document, b"world")


def test_unsupported_document_format(parser):
    content = b"%PDF-1.7\n%%EOF"

    document = Document.from_bytes("report.pdf", content)

    with pytest.raises(UnsupportedDocumentError):
        parser.parse(document, content)


@pytest.mark.parametrize(
    "content",
    [
        b"\xff\xfe",
        b"\xc3\x28",
        b"%PDF-1.7\n%%EOF",
    ],
)
def test_rejected_text_format(parser, content):
    document = Document.from_bytes("notes.txt", content)

    with pytest.raises(UnsupportedDocumentError):
        parser.parse(document, content)


@pytest.mark.parametrize(
    "content",
    [
        b" ",
        b"\n\t",
        b"\xef\xbb\xbf",
        b"hello\x00world",
        b"hello\x1bworld",
    ],
)
def test_invalid_text_content(parser, content):
    document = Document.from_bytes("notes.txt", content)

    with pytest.raises(InvalidInputError):
        parser.parse(document, content)


def test_decode_text_content():
    assert decode_text_content(b"hello") == "hello"


def test_decode_non_binary_content():
    with pytest.raises(InvalidInputError):
        decode_text_content("hello")


def test_sensitive_content_not_exposed(parser):
    original = b"PRIVATE_DOCUMENT_CONTENT"

    document = Document.from_bytes(
        "private.txt",
        original,
    )

    modified = b"x" * len(original)

    with pytest.raises(InvalidInputError) as captured:
        parser.parse(document, modified)

    response = captured.value.to_public_dict()

    assert "PRIVATE_DOCUMENT_CONTENT" not in str(response)


def test_repeated_extraction_preserves_identity(parser, validator):
    content = b"Repeated extraction"

    document = validator.validate("notes.txt", content)

    first = parser.parse(document, content)
    second = parser.parse(document, content)

    assert first == second
    assert first.document.document_id == document.document_id
    assert second.document.document_id == document.document_id
