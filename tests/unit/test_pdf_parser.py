"""Tests for real PDF document extraction."""

from io import BytesIO

import pytest
from pypdf import PdfWriter

from nexusai.application.services.document_validation import DocumentValidator
from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentProcessingError,
    InvalidInputError,
    UnsupportedDocumentError,
)
from nexusai.domain.entities.document import Document
from nexusai.domain.interfaces.document_parser import DocumentParser
from nexusai.infrastructure.parsers.pdf_parser import PdfDocumentParser


def make_pdf(*texts: str) -> bytes:
    """Generate a valid PDF with independently constructed objects."""

    kids = " ".join(f"{4 + index * 2} 0 R" for index in range(len(texts)))

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        (f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>").encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    for index, text in enumerate(texts):
        stream_id = 5 + index * 2

        page = (
            "<< /Type /Page /Parent 2 0 R "
            "/MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {stream_id} 0 R >>"
        ).encode()

        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

        stream = (f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET").encode("ascii")

        if not text:
            stream = b""

        stream_object = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )

        objects.extend([page, stream_object])

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []

    for number, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))

        pdf.extend(f"{number} 0 obj\n".encode())
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")

    xref_position = len(pdf)

    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    pdf.extend(b"0000000000 65535 f \n")

    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())

    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} "
            "/Root 1 0 R >>\n"
            f"startxref\n{xref_position}\n%%EOF\n"
        ).encode()
    )

    return bytes(pdf)


@pytest.fixture
def parser():
    return PdfDocumentParser()


@pytest.fixture
def pdf_content():
    return make_pdf(
        "NexusAI Document Intelligence",
        "",
        "Retrieval-Augmented Generation",
    )


@pytest.fixture
def document(pdf_content):
    return DocumentValidator().validate(
        "research.pdf",
        pdf_content,
    )


def test_real_pdf_file(
    tmp_path,
    parser,
    document,
    pdf_content,
):
    path = tmp_path / "research.pdf"
    path.write_bytes(pdf_content)

    parsed = parser.parse(
        document,
        path.read_bytes(),
    )

    assert parsed.document is document
    assert parsed.page_count == 3
    assert parsed.pages[0].text.strip() == ("NexusAI Document Intelligence")
    assert parsed.pages[2].text.strip() == ("Retrieval-Augmented Generation")


def test_page_order(parser, document, pdf_content):
    parsed = parser.parse(document, pdf_content)

    assert [page.page_number for page in parsed.pages] == [1, 2, 3]


def test_blank_page_preserved(
    parser,
    document,
    pdf_content,
):
    parsed = parser.parse(document, pdf_content)

    assert parsed.pages[1].text == ""
    assert not parsed.pages[1].has_text


def test_combined_text(parser, document, pdf_content):
    parsed = parser.parse(document, pdf_content)

    assert "NexusAI" in parsed.text
    assert "Retrieval-Augmented Generation" in parsed.text

    assert parsed.character_count == sum(len(page.text) for page in parsed.pages)


def test_single_page(parser):
    content = make_pdf("Artificial Intelligence")
    document = Document.from_bytes("single.pdf", content)

    parsed = parser.parse(document, content)

    assert parsed.page_count == 1


def test_all_blank_pages(parser):
    content = make_pdf("", "")
    document = Document.from_bytes("blank.pdf", content)

    with pytest.raises(DocumentProcessingError):
        parser.parse(document, content)


def test_no_pages(parser):
    content = make_pdf()
    document = Document.from_bytes("empty.pdf", content)

    with pytest.raises(DocumentProcessingError):
        parser.parse(document, content)


def test_corrupted_pdf(parser):
    content = b"%PDF-1.7\n%%EOF\n"

    document = DocumentValidator().validate(
        "corrupted.pdf",
        content,
    )

    with pytest.raises(DocumentProcessingError) as caught:
        parser.parse(document, content)

    assert caught.value.__cause__ is not None


def test_encrypted_pdf(parser):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)

    # Legacy encryption is used only for this synthetic test fixture.
    writer.encrypt("fixture-password", algorithm="RC4-128")

    with BytesIO() as buffer:
        writer.write(buffer)
        content = buffer.getvalue()

    document = Document.from_bytes(
        "encrypted.pdf",
        content,
    )

    with pytest.raises(
        DocumentProcessingError,
        match="Encrypted",
    ):
        parser.parse(document, content)


def test_wrong_document_format(parser):
    content = b"Plain text"
    document = Document.from_bytes("notes.txt", content)

    with pytest.raises(UnsupportedDocumentError):
        parser.parse(document, content)


def test_modified_size(parser, document, pdf_content):
    with pytest.raises(InvalidInputError):
        parser.parse(document, pdf_content + b"x")


def test_modified_fingerprint(
    parser,
    document,
    pdf_content,
):
    modified = pdf_content.replace(
        b"NexusAI",
        b"NexusXX",
    )

    assert len(modified) == len(pdf_content)

    with pytest.raises(InvalidInputError):
        parser.parse(document, modified)


@pytest.mark.parametrize("content", [None, "pdf", 123])
def test_invalid_content(parser, document, content):
    with pytest.raises(InvalidInputError):
        parser.parse(document, content)


def test_invalid_document(parser, pdf_content):
    with pytest.raises(InvalidInputError):
        parser.parse(None, pdf_content)


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, False, 1.5, None, "100"],
)
def test_invalid_page_limit(limit):
    with pytest.raises(ConfigurationError):
        PdfDocumentParser(max_pages=limit)


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, False, 1.5, None, "100"],
)
def test_invalid_character_limit(limit):
    with pytest.raises(ConfigurationError):
        PdfDocumentParser(max_characters=limit)


def test_exact_page_limit(document, pdf_content):
    parser = PdfDocumentParser(max_pages=3)

    assert parser.parse(document, pdf_content).page_count == 3


def test_page_limit_exceeded(document, pdf_content):
    parser = PdfDocumentParser(max_pages=2)

    with pytest.raises(
        DocumentProcessingError,
        match="page limit",
    ):
        parser.parse(document, pdf_content)


def test_exact_character_limit(
    parser,
    document,
    pdf_content,
):
    baseline = parser.parse(document, pdf_content)

    restricted = PdfDocumentParser(
        max_characters=baseline.character_count,
    )

    result = restricted.parse(document, pdf_content)

    assert result.character_count == baseline.character_count


def test_character_limit_exceeded(document, pdf_content):
    parser = PdfDocumentParser(max_characters=5)

    with pytest.raises(
        DocumentProcessingError,
        match="character limit",
    ):
        parser.parse(document, pdf_content)


def test_parser_contract(document, pdf_content):
    parser: DocumentParser = PdfDocumentParser()

    assert parser.parse(document, pdf_content).page_count == 3


def test_content_privacy(parser):
    content = make_pdf("PRIVATE_DOCUMENT_CONTENT")
    document = Document.from_bytes("private.pdf", content)

    parsed = parser.parse(document, content)

    assert "PRIVATE_DOCUMENT_CONTENT" not in repr(parsed)
    assert "PRIVATE_DOCUMENT_CONTENT" not in repr(parsed.pages[0])


def test_real_pdf_ingestion(pdf_content):
    from nexusai.bootstrap import create_document_ingestion_service

    service = create_document_ingestion_service()

    result = service.ingest("research.pdf", pdf_content)

    assert result.parsed_document.page_count == 3
    assert result.metrics.page_count == 3
    assert result.metrics.source_bytes == len(pdf_content)
    assert result.metrics.elapsed_ms >= 0
    assert "NexusAI" in result.parsed_document.text
    assert not result.parsed_document.pages[1].has_text
