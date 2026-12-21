"""Tests for immutable document chunks and boundary-aware splitting."""

from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from uuid import uuid4

import pytest

from nexusai.application.services.text_chunking import TextChunker
from nexusai.bootstrap import create_document_ingestion_service
from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentProcessingError,
    InvalidInputError,
)
from nexusai.domain.entities.document import Document
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.parsed_document import (
    DocumentPage,
    ParsedDocument,
)


def parsed_text(text):
    return (
        create_document_ingestion_service()
        .ingest(
            "notes.txt",
            text.encode(),
        )
        .parsed_document
    )


@pytest.fixture
def base_chunk():
    return DocumentChunk(
        document_id=uuid4(),
        page_number=1,
        chunk_number=1,
        start_offset=10,
        text="Artificial intelligence",
    )


def test_chunk_metadata(base_chunk):
    assert base_chunk.page_number == 1
    assert base_chunk.chunk_number == 1
    assert base_chunk.start_offset == 10
    assert base_chunk.end_offset == 33
    assert base_chunk.character_count == 23


def test_chunk_fingerprint(base_chunk):
    assert base_chunk.sha256 == sha256(base_chunk.text.encode()).hexdigest()


def test_chunk_identifier(base_chunk):
    assert base_chunk.chunk_id.version == 5

    identical = replace(base_chunk)

    assert identical.chunk_id == base_chunk.chunk_id


def test_changed_chunk_content(base_chunk):
    changed = replace(
        base_chunk,
        text="Machine learning",
    )

    assert changed.chunk_id != base_chunk.chunk_id
    assert changed.sha256 != base_chunk.sha256


def test_changed_chunk_location(base_chunk):
    changed = replace(base_chunk, start_offset=20)

    assert changed.chunk_id != base_chunk.chunk_id
    assert changed.sha256 == base_chunk.sha256


def test_chunk_immutability(base_chunk):
    with pytest.raises(FrozenInstanceError):
        base_chunk.text = "Modified"


def test_chunk_content_privacy(base_chunk):
    assert base_chunk.text not in repr(base_chunk)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("document_id", None),
        ("page_number", 0),
        ("page_number", True),
        ("page_number", 1.5),
        ("chunk_number", -1),
        ("start_offset", -1),
        ("start_offset", True),
        ("start_offset", "10"),
        ("text", None),
        ("text", b"hello"),
        ("text", ""),
        ("text", "   "),
        ("text", "\ud800"),
    ],
)
def test_invalid_chunk(base_chunk, field, value):
    with pytest.raises(InvalidInputError):
        replace(base_chunk, **{field: value})


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, False, 1.5, None, "100"],
)
def test_invalid_chunk_size(limit):
    with pytest.raises(ConfigurationError):
        TextChunker(
            max_characters=limit,
            overlap_characters=0,
        )


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, 1.5, None],
)
def test_invalid_maximum_chunks(limit):
    with pytest.raises(ConfigurationError):
        TextChunker(max_chunks=limit)


@pytest.mark.parametrize(
    "overlap",
    [-1, True, False, 1.5, None, 11],
)
def test_invalid_overlap(overlap):
    with pytest.raises(ConfigurationError):
        TextChunker(
            max_characters=20,
            overlap_characters=overlap,
        )


def test_single_chunk():
    parsed = parsed_text("NexusAI")

    result = TextChunker().chunk(parsed)

    assert len(result.chunks) == 1
    assert result.chunks[0].text == "NexusAI"
    assert result.chunks[0].start_offset == 0
    assert result.chunks[0].end_offset == 7


def test_empty_overlap():
    parsed = parsed_text("x" * 30)

    result = TextChunker(
        max_characters=12,
        overlap_characters=0,
    ).chunk(parsed)

    assert [(chunk.start_offset, chunk.end_offset) for chunk in result.chunks] == [
        (0, 12),
        (12, 24),
        (24, 30),
    ]


def test_overlapping_chunks():
    parsed = parsed_text("x" * 75)

    result = TextChunker(
        max_characters=20,
        overlap_characters=5,
    ).chunk(parsed)

    for left, right in zip(
        result.chunks,
        result.chunks[1:],
        strict=False,
    ):
        assert left.end_offset - right.start_offset == 5
        assert left.text[-5:] == right.text[:5]


@pytest.mark.parametrize(
    ("separator", "expected_end"),
    [
        ("\n\n", 24),
        (". ", 24),
        (" ", 23),
    ],
)
def test_preferred_boundaries(separator, expected_end):
    text = "A" * 22 + separator + "B" * 40

    result = TextChunker(
        max_characters=30,
        overlap_characters=5,
    ).chunk(parsed_text(text))

    assert result.chunks[0].end_offset == expected_end


def test_early_boundary_ignored():
    text = "A B" + "C" * 50

    result = TextChunker(
        max_characters=20,
        overlap_characters=5,
    ).chunk(parsed_text(text))

    assert result.chunks[0].end_offset == 20


def test_exact_character_offsets():
    parsed = parsed_text("NexusAI supports artificial intelligence. " * 20)

    result = TextChunker(
        max_characters=100,
        overlap_characters=20,
    ).chunk(parsed)

    for number, chunk in enumerate(result.chunks, start=1):
        assert chunk.text == parsed.pages[0].text[chunk.start_offset : chunk.end_offset]
        assert chunk.character_count <= 100
        assert chunk.chunk_number == number


def test_preserve_non_whitespace_characters():
    parsed = parsed_text("A" * 30 + " " * 100 + "B" * 50)

    result = TextChunker(
        max_characters=20,
        overlap_characters=5,
    ).chunk(parsed)

    covered = {
        position
        for chunk in result.chunks
        for position in range(
            chunk.start_offset,
            chunk.end_offset,
        )
    }

    required = {
        position
        for position, character in enumerate(parsed.text)
        if not character.isspace()
    }

    assert required <= covered
    assert all(chunk.text.strip() for chunk in result.chunks)


def test_multiple_pages():
    document = Document.from_bytes(
        "research.pdf",
        b"synthetic document metadata",
    )

    parsed = ParsedDocument(
        document=document,
        pages=(
            DocumentPage(1, "Artificial intelligence"),
            DocumentPage(2, ""),
            DocumentPage(3, "Machine learning and RAG"),
        ),
    )

    result = TextChunker(
        max_characters=12,
        overlap_characters=3,
    ).chunk(parsed)

    assert {chunk.page_number for chunk in result.chunks} == {1, 3}

    for chunk in result.chunks:
        source = parsed.pages[chunk.page_number - 1].text

        assert chunk.text == source[chunk.start_offset : chunk.end_offset]

        assert chunk.document_id == document.document_id


def test_multilingual_chunking():
    parsed = parsed_text("Sannu duniya. 你好世界。 مرحباً بالعالم. " * 10)

    result = TextChunker(
        max_characters=40,
        overlap_characters=10,
    ).chunk(parsed)

    for chunk in result.chunks:
        assert chunk.text == parsed.text[chunk.start_offset : chunk.end_offset]

        assert chunk.sha256 == sha256(chunk.text.encode()).hexdigest()


def test_deterministic_chunking():
    parsed = parsed_text("NexusAI semantic search. " * 20)

    chunker = TextChunker(
        max_characters=50,
        overlap_characters=10,
    )

    first = chunker.chunk(parsed)
    second = chunker.chunk(parsed)

    assert first.chunks == second.chunks


def test_chunking_metrics():
    parsed = parsed_text("x" * 75)

    result = TextChunker(
        max_characters=20,
        overlap_characters=5,
    ).chunk(parsed)

    assert result.metrics.source_characters == 75
    assert result.metrics.chunk_count == len(result.chunks)

    assert result.metrics.total_chunk_characters == sum(
        chunk.character_count for chunk in result.chunks
    )

    assert result.metrics.total_chunk_characters > 75
    assert result.metrics.elapsed_ms >= 0


def test_maximum_chunk_limit():
    parsed = parsed_text("x" * 100)

    with pytest.raises(
        DocumentProcessingError,
        match="chunk limit",
    ):
        TextChunker(
            max_characters=10,
            overlap_characters=0,
            max_chunks=2,
        ).chunk(parsed)


def test_exact_chunk_limit():
    parsed = parsed_text("x" * 20)

    result = TextChunker(
        max_characters=10,
        overlap_characters=0,
        max_chunks=2,
    ).chunk(parsed)

    assert len(result.chunks) == 2


def test_minimum_chunk_size():
    result = TextChunker(
        max_characters=1,
        overlap_characters=0,
    ).chunk(parsed_text("AI"))

    assert [chunk.text for chunk in result.chunks] == ["A", "I"]


def test_invalid_parsed_document():
    with pytest.raises(InvalidInputError):
        TextChunker().chunk(None)
