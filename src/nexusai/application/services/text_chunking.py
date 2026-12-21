"""Boundary-aware document text chunking."""

from dataclasses import dataclass
from re import compile
from time import perf_counter

from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentProcessingError,
    InvalidInputError,
)
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.entities.parsed_document import ParsedDocument

DEFAULT_CHUNK_SIZE = 1000
DEFAULT_CHUNK_OVERLAP = 150
DEFAULT_MAX_CHUNKS = 20_000

BOUNDARY_PATTERNS = (
    compile(r"\n[ \t]*\n"),
    compile(r"[.!?。！？](?:\s+|$)"),
    compile(r"\s+"),
)


@dataclass(frozen=True, slots=True)
class ChunkingMetrics:
    """Operational metrics for text chunking."""

    source_characters: int
    chunk_count: int
    total_chunk_characters: int
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class ChunkingResult:
    """Ordered document chunks and processing metrics."""

    chunks: tuple[DocumentChunk, ...]
    metrics: ChunkingMetrics


@dataclass(frozen=True, slots=True)
class TextChunker:
    """Split extracted pages while preserving source locations."""

    max_characters: int = DEFAULT_CHUNK_SIZE
    overlap_characters: int = DEFAULT_CHUNK_OVERLAP
    max_chunks: int = DEFAULT_MAX_CHUNKS

    def __post_init__(self) -> None:
        """Validate chunking configuration."""

        for limit in (self.max_characters, self.max_chunks):
            if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
                raise ConfigurationError("Chunking limits must be positive integers.")

        if (
            isinstance(self.overlap_characters, bool)
            or not isinstance(self.overlap_characters, int)
            or self.overlap_characters < 0
            or self.overlap_characters > self.max_characters // 2
        ):
            raise ConfigurationError(
                "Overlap must be between zero and half the chunk size."
            )

    def _choose_end(
        self,
        text: str,
        start: int,
    ) -> int:
        """Prefer paragraph, sentence and whitespace boundaries."""

        hard_end = min(
            start + self.max_characters,
            len(text),
        )

        if hard_end == len(text):
            return hard_end

        window = text[start:hard_end]

        minimum = max(
            self.max_characters * 3 // 4,
            self.overlap_characters + 1,
        )

        for pattern in BOUNDARY_PATTERNS:
            boundaries = [
                match.end()
                for match in pattern.finditer(window)
                if match.end() >= minimum
            ]

            if boundaries:
                return start + boundaries[-1]

        return hard_end

    def chunk(
        self,
        parsed_document: ParsedDocument,
    ) -> ChunkingResult:
        """Generate immutable, page-aware document chunks."""

        if not isinstance(parsed_document, ParsedDocument):
            raise InvalidInputError("Invalid parsed document.")

        started = perf_counter()

        chunks: list[DocumentChunk] = []

        for page in parsed_document.pages:
            if not page.has_text:
                continue

            start = 0
            text = page.text

            while start < len(text):
                end = self._choose_end(text, start)

                segment = text[start:end]

                if segment.strip():
                    if len(chunks) >= self.max_chunks:
                        raise DocumentProcessingError(
                            "Document exceeds the configured chunk limit."
                        )

                    chunks.append(
                        DocumentChunk(
                            document_id=(parsed_document.document.document_id),
                            page_number=page.page_number,
                            chunk_number=len(chunks) + 1,
                            start_offset=start,
                            text=segment,
                        )
                    )

                if end == len(text):
                    break

                start = end - self.overlap_characters

        metrics = ChunkingMetrics(
            source_characters=parsed_document.character_count,
            chunk_count=len(chunks),
            total_chunk_characters=sum(chunk.character_count for chunk in chunks),
            elapsed_ms=(perf_counter() - started) * 1000,
        )

        return ChunkingResult(
            chunks=tuple(chunks),
            metrics=metrics,
        )
