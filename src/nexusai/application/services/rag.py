"""Unified retrieval-augmented generation service."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from time import perf_counter
from uuid import UUID

from nexusai.application.services.document_intelligence import (
    DocumentIntelligenceService,
    IndexingResult,
)
from nexusai.application.services.grounded_context import (
    INSUFFICIENT_EVIDENCE,
    EvidenceSource,
    GroundedContextBuilder,
    validate_previous_question,
)
from nexusai.core.exceptions import (
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.interfaces.language_model import (
    GenerationResult,
    LanguageModel,
)

CITATION_PATTERN = re.compile(r"\[S[1-9][0-9]*\]")

UNVERIFIED_ANSWER = (
    "A valid source citation could not be established for the generated answer."
)

ANSWER_INSTRUCTIONS = (
    "\nIf the question cannot be answered from the supplied evidence, "
    f"return exactly: {INSUFFICIENT_EVIDENCE}\n"
    "Otherwise, support the answer using individual citations "
    "in the format [S1] or [S2]. "
    "Do not combine citation identifiers inside one pair of brackets. "
    "Do not use square brackets for any other purpose."
)


class AnswerStatus(StrEnum):
    """Outcome of an evidence-based generation request."""

    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    INVALID_CITATIONS = "invalid_citations"


@dataclass(frozen=True, slots=True)
class GenerationMetrics:
    """Safe generation statistics without unverified model text."""

    model_key: str
    input_tokens: int
    output_tokens: int
    elapsed_ms: float
    load_ms: float
    tokens_per_second: float


@dataclass(frozen=True, slots=True)
class RagResult:
    """Validated answer with source references and runtime metrics."""

    status: AnswerStatus
    answer: str = field(repr=False)
    citations: tuple[EvidenceSource, ...]

    retrieved_count: int
    retrieved_document_ids: tuple[UUID, ...]
    selected_count: int

    retrieval_ms: float
    context_ms: float
    elapsed_ms: float

    generation: GenerationMetrics | None

    @property
    def answered(self) -> bool:
        return self.status == AnswerStatus.ANSWERED

    @property
    def citation_count(self) -> int:
        return len(self.citations)


def _resolve_citations(
    answer: str,
    sources: tuple[EvidenceSource, ...],
) -> tuple[EvidenceSource, ...] | None:
    """Resolve only well-formed citations present in supplied evidence."""

    markers = CITATION_PATTERN.findall(answer)
    body = CITATION_PATTERN.sub("", answer)

    if (
        not markers
        or "[" in body
        or "]" in body
        or not any(character.isalnum() for character in body)
    ):
        return None

    available = {source.citation: source for source in sources}

    resolved: list[EvidenceSource] = []

    for marker in dict.fromkeys(markers):
        if marker not in available:
            return None

        resolved.append(available[marker])

    return tuple(resolved)


@dataclass(frozen=True, slots=True)
class RagService:
    """Coordinate indexing, retrieval and grounded local generation."""

    knowledge: DocumentIntelligenceService
    context_builder: GroundedContextBuilder
    model: LanguageModel

    def index_document(
        self,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        """Register a document in the persistent knowledge base."""

        return self.knowledge.index_document(filename, content)

    def ask(
        self,
        question: str,
        *,
        top_k: int = 5,
        document_id: UUID | None = None,
        page_number: int | None = None,
        previous_question: str | None = None,
    ) -> RagResult:
        """Answer a question with validated source references."""

        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > 1000
        ):
            raise InvalidInputError("Invalid question.")

        try:
            question.encode()
        except UnicodeEncodeError:
            raise InvalidInputError("Question contains invalid Unicode.") from None

        if (
            isinstance(top_k, bool)
            or not isinstance(top_k, int)
            or not 1 <= top_k <= 20
        ):
            raise InvalidInputError("Invalid retrieval limit.")

        if document_id is not None and not isinstance(document_id, UUID):
            raise InvalidInputError("Invalid document filter.")

        if page_number is not None and (
            isinstance(page_number, bool)
            or not isinstance(page_number, int)
            or page_number <= 0
        ):
            raise InvalidInputError("Invalid page filter.")

        validate_previous_question(previous_question)

        started = perf_counter()

        retrieval_query = question

        if previous_question is not None:
            combined = f"{question}\n{previous_question}"

            if len(combined) <= 1000:
                retrieval_query = combined

        try:
            retrieval = self.knowledge.search(
                retrieval_query,
                top_k=top_k,
                document_id=document_id,
                page_number=page_number,
            )
        except InvalidInputError:
            if retrieval_query == question:
                raise

            # Fall back when the combined query exceeds model limits.
            retrieval = self.knowledge.search(
                question,
                top_k=top_k,
                document_id=document_id,
                page_number=page_number,
            )

        context_started = perf_counter()

        context = self.context_builder.build(
            question,
            retrieval,
            previous_question=previous_question,
        )

        context_ms = (perf_counter() - context_started) * 1000

        status = AnswerStatus.INSUFFICIENT_EVIDENCE
        answer = INSUFFICIENT_EVIDENCE
        citations: tuple[EvidenceSource, ...] = ()
        metrics: GenerationMetrics | None = None

        if context.has_evidence:
            generated = self.model.generate(
                system_prompt=(context.system_prompt + ANSWER_INSTRUCTIONS),
                user_prompt=context.user_prompt,
            )

            if (
                not isinstance(generated, GenerationResult)
                or not isinstance(generated.text, str)
                or generated.model_key != self.model.model_key
            ):
                raise ModelUnavailableError("Invalid generation provider response.")

            metrics = GenerationMetrics(
                model_key=generated.model_key,
                input_tokens=generated.input_tokens,
                output_tokens=generated.output_tokens,
                elapsed_ms=generated.elapsed_ms,
                load_ms=generated.load_ms,
                tokens_per_second=generated.tokens_per_second,
            )

            text = generated.text.strip()

            if text != INSUFFICIENT_EVIDENCE:
                verified = _resolve_citations(
                    text,
                    context.sources,
                )

                if verified is None:
                    status = AnswerStatus.INVALID_CITATIONS
                    answer = UNVERIFIED_ANSWER
                else:
                    status = AnswerStatus.ANSWERED
                    answer = text
                    citations = verified

        return RagResult(
            status=status,
            answer=answer,
            citations=citations,
            retrieved_count=retrieval.result_count,
            retrieved_document_ids=tuple(
                hit.document.document_id for hit in retrieval.hits
            ),
            selected_count=context.source_count,
            retrieval_ms=retrieval.elapsed_ms,
            context_ms=context_ms,
            elapsed_ms=(perf_counter() - started) * 1000,
            generation=metrics,
        )
