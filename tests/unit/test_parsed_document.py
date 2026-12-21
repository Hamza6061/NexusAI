"""Unit tests for parsed document domain entities."""

from dataclasses import FrozenInstanceError, replace

import pytest

from nexusai.core.exceptions import (
    DocumentProcessingError,
    InvalidInputError,
)
from nexusai.domain.entities.document import Document
from nexusai.domain.entities.parsed_document import (
    DocumentPage,
    ParsedDocument,
)
from nexusai.domain.interfaces.document_parser import DocumentParser


@pytest.fixture
def text_document():
    return Document.from_bytes("notes.txt", b"hello")


@pytest.fixture
def pdf_document():
    return Document.from_bytes("report.pdf", b"test metadata")


@pytest.fixture
def parsed_document(text_document):
    return ParsedDocument(
        document=text_document,
        pages=(DocumentPage(1, "hello"),),
    )


def test_page_creation():
    page = DocumentPage(1, "Hello NexusAI")

    assert page.page_number == 1
    assert page.text == "Hello NexusAI"
    assert page.has_text is True
    assert page.character_count == 13


@pytest.mark.parametrize(
    "number",
    [0, -1, True, False, 1.5, None, "1"],
)
def test_invalid_page_number(number):
    with pytest.raises(InvalidInputError):
        DocumentPage(number, "hello")


@pytest.mark.parametrize(
    "text",
    [None, 123, b"hello", ["hello"]],
)
def test_invalid_page_content(text):
    with pytest.raises(InvalidInputError):
        DocumentPage(1, text)


@pytest.mark.parametrize(
    "text",
    ["", " ", "\n\t"],
)
def test_blank_page(text):
    page = DocumentPage(1, text)

    assert page.has_text is False
    assert page.character_count == len(text)


def test_multilingual_page():
    text = "Sannu! 你好，مرحباً"

    page = DocumentPage(1, text)

    assert page.has_text is True
    assert page.character_count == len(text)


def test_page_immutability():
    page = DocumentPage(1, "hello")

    with pytest.raises(FrozenInstanceError):
        page.text = "modified"


def test_page_representation_excludes_text():
    page = DocumentPage(
        1,
        "PRIVATE_DOCUMENT_CONTENT",
    )

    assert "PRIVATE_DOCUMENT_CONTENT" not in repr(page)


def test_parsed_document(parsed_document, text_document):
    assert parsed_document.document is text_document
    assert parsed_document.page_count == 1
    assert parsed_document.character_count == 5
    assert parsed_document.text == "hello"


def test_multiple_pdf_pages(pdf_document):
    parsed = ParsedDocument(
        document=pdf_document,
        pages=(
            DocumentPage(1, "First page"),
            DocumentPage(2, "Second page"),
            DocumentPage(3, "Third page"),
        ),
    )

    assert parsed.page_count == 3

    assert parsed.character_count == sum(len(page.text) for page in parsed.pages)

    assert parsed.text == ("First page\n\nSecond page\n\nThird page")


def test_preserves_blank_pdf_pages(pdf_document):
    parsed = ParsedDocument(
        document=pdf_document,
        pages=(
            DocumentPage(1, "First page"),
            DocumentPage(2, ""),
            DocumentPage(3, "Third page"),
        ),
    )

    assert parsed.page_count == 3
    assert parsed.pages[1].has_text is False
    assert parsed.pages[2].page_number == 3
    assert parsed.text == "First page\n\n\n\nThird page"


def test_invalid_document_metadata():
    with pytest.raises(InvalidInputError):
        ParsedDocument(
            document=None,
            pages=(DocumentPage(1, "hello"),),
        )


def test_mutable_page_collection_rejected(text_document):
    with pytest.raises(InvalidInputError):
        ParsedDocument(
            document=text_document,
            pages=[DocumentPage(1, "hello")],
        )


def test_empty_document_pages(pdf_document):
    with pytest.raises(DocumentProcessingError):
        ParsedDocument(
            document=pdf_document,
            pages=(),
        )


def test_invalid_page_object(pdf_document):
    with pytest.raises(InvalidInputError):
        ParsedDocument(
            document=pdf_document,
            pages=("invalid",),
        )


@pytest.mark.parametrize(
    "numbers",
    [
        (2,),
        (1, 1),
        (1, 3),
        (2, 1),
    ],
)
def test_invalid_page_sequence(pdf_document, numbers):
    pages = tuple(DocumentPage(number, "hello") for number in numbers)

    with pytest.raises(InvalidInputError):
        ParsedDocument(
            document=pdf_document,
            pages=pages,
        )


def test_text_document_multiple_pages(text_document):
    with pytest.raises(InvalidInputError):
        ParsedDocument(
            document=text_document,
            pages=(
                DocumentPage(1, "First"),
                DocumentPage(2, "Second"),
            ),
        )


def test_document_without_extractable_text(pdf_document):
    with pytest.raises(DocumentProcessingError):
        ParsedDocument(
            document=pdf_document,
            pages=(
                DocumentPage(1, ""),
                DocumentPage(2, " \n\t"),
            ),
        )


def test_text_document_without_extractable_text(text_document):
    with pytest.raises(DocumentProcessingError):
        ParsedDocument(
            document=text_document,
            pages=(DocumentPage(1, ""),),
        )


def test_parsed_document_immutability(parsed_document):
    with pytest.raises(FrozenInstanceError):
        parsed_document.pages = ()


def test_parsed_document_replacement(parsed_document):
    updated = replace(
        parsed_document,
        pages=(DocumentPage(1, "updated"),),
    )

    assert updated.text == "updated"
    assert parsed_document.text == "hello"


def test_parsed_representation_excludes_content(text_document):
    parsed = ParsedDocument(
        document=text_document,
        pages=(DocumentPage(1, "PRIVATE_DOCUMENT_CONTENT"),),
    )

    assert "PRIVATE_DOCUMENT_CONTENT" not in repr(parsed)


def test_parser_interface(text_document):

    class ExampleParser:
        def parse(
            self,
            document: Document,
            content: bytes,
        ) -> ParsedDocument:
            return ParsedDocument(
                document=document,
                pages=(DocumentPage(1, content.decode()),),
            )

    parser: DocumentParser = ExampleParser()

    result = parser.parse(text_document, b"hello")

    assert result.document is text_document
    assert result.page_count == 1
    assert result.text == "hello"
