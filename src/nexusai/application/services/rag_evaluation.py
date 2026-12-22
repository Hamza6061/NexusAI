"""Reproducible document intelligence evaluation metrics."""

import re
from dataclasses import dataclass, field
from math import ceil
from statistics import fmean, median
from uuid import UUID

from nexusai.application.services.rag import (
    CITATION_PATTERN,
    AnswerStatus,
    RagResult,
)


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    """Reference question and expected evidence."""

    case_id: str
    question: str
    relevant_documents: tuple[str, ...]
    required_phrases: tuple[tuple[str, ...], ...] = ()
    forbidden_phrases: tuple[str, ...] = ()

    @property
    def answerable(self) -> bool:
        return bool(self.relevant_documents)


@dataclass(frozen=True, slots=True)
class RetrievalMetrics:
    precision: float
    recall: float
    reciprocal_rank: float
    hit_at_one: float


@dataclass(frozen=True, slots=True)
class CaseEvaluation:
    case_id: str
    answerable: bool
    status: AnswerStatus
    passed: bool
    retrieval: RetrievalMetrics | None
    phrase_match: bool | None
    source_match: bool
    retrieved_documents: tuple[str, ...]
    cited_documents: tuple[str, ...]
    latency_ms: float
    generation_tps: float | None
    answer: str = field(repr=False)


def retrieval_metrics(
    retrieved: tuple[str, ...],
    relevant: tuple[str, ...],
    *,
    k: int,
) -> RetrievalMetrics:
    """Score unique relevant documents within ranked chunk hits."""

    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        raise ValueError("Invalid retrieval evaluation limit.")

    expected = set(relevant)

    if not expected:
        raise ValueError("Retrieval metrics require relevant reference documents.")

    ranked = retrieved[:k]
    matched = len(set(ranked) & expected)

    reciprocal_rank = next(
        (
            1.0 / rank
            for rank, document in enumerate(ranked, start=1)
            if document in expected
        ),
        0.0,
    )

    return RetrievalMetrics(
        precision=matched / k,
        recall=matched / len(expected),
        reciprocal_rank=reciprocal_rank,
        hit_at_one=float(bool(ranked) and ranked[0] in expected),
    )


def _normalise(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _contains_phrase(answer: str, phrase: str) -> bool:
    normalised = _normalise(phrase)

    return bool(normalised) and (f" {normalised} " in f" {_normalise(answer)} ")


def evaluate_case(
    case: EvaluationCase,
    result: RagResult,
    document_names: dict[UUID, str],
    *,
    top_k: int,
) -> CaseEvaluation:
    """Evaluate one actual RAG response against its reference rubric."""

    retrieved = tuple(
        document_names[document_id] for document_id in result.retrieved_document_ids
    )

    cited = tuple(dict.fromkeys(source.filename for source in result.citations))

    source_match = set(cited) == set(case.relevant_documents)

    retrieval: RetrievalMetrics | None = None
    phrase_match: bool | None = None

    if case.answerable:
        retrieval = retrieval_metrics(
            retrieved,
            case.relevant_documents,
            k=top_k,
        )

        text = CITATION_PATTERN.sub("", result.answer)

        phrase_match = (
            result.answered
            and all(
                any(_contains_phrase(text, alternative) for alternative in group)
                for group in case.required_phrases
            )
            and not any(
                _contains_phrase(text, forbidden)
                for forbidden in case.forbidden_phrases
            )
        )

        passed = result.answered and phrase_match and source_match

    else:
        passed = result.status == AnswerStatus.INSUFFICIENT_EVIDENCE and not cited

    return CaseEvaluation(
        case_id=case.case_id,
        answerable=case.answerable,
        status=result.status,
        passed=passed,
        retrieval=retrieval,
        phrase_match=phrase_match,
        source_match=source_match,
        retrieved_documents=retrieved,
        cited_documents=cited,
        latency_ms=result.elapsed_ms,
        generation_tps=(
            result.generation.tokens_per_second
            if result.generation is not None
            else None
        ),
        answer=result.answer,
    )


def _average(values: list[float]) -> float | None:
    return fmean(values) if values else None


def summarise(
    results: tuple[CaseEvaluation, ...],
) -> dict[str, int | float | None]:
    """Aggregate quality and latency without inventing missing scores."""

    if not results:
        raise ValueError("Evaluation requires at least one case.")

    answerable = [item for item in results if item.answerable]

    unanswerable = [item for item in results if not item.answerable]

    retrieval = [item.retrieval for item in answerable if item.retrieval is not None]

    latencies = sorted(item.latency_ms for item in results)

    generation = [
        item.generation_tps for item in results if item.generation_tps is not None
    ]

    return {
        "cases": len(results),
        "passed": sum(item.passed for item in results),
        "answerable_cases": len(answerable),
        "unanswerable_cases": len(unanswerable),
        "pass_rate": fmean(float(item.passed) for item in results),
        "answerable_pass_rate": _average([float(item.passed) for item in answerable]),
        "phrase_match_rate": _average(
            [float(bool(item.phrase_match)) for item in answerable]
        ),
        "correct_source_rate": _average(
            [float(item.source_match) for item in answerable]
        ),
        "abstention_rate": _average([float(item.passed) for item in unanswerable]),
        "unsupported_answer_rate": _average(
            [float(item.status == AnswerStatus.ANSWERED) for item in unanswerable]
        ),
        "invalid_citation_rate": fmean(
            float(item.status == AnswerStatus.INVALID_CITATIONS) for item in results
        ),
        "precision_at_k": _average([item.precision for item in retrieval]),
        "recall_at_k": _average([item.recall for item in retrieval]),
        "mrr_at_k": _average([item.reciprocal_rank for item in retrieval]),
        "top_one_accuracy": _average([item.hit_at_one for item in retrieval]),
        "mean_latency_ms": fmean(latencies),
        "p50_latency_ms": median(latencies),
        "p95_latency_ms": latencies[ceil(0.95 * len(latencies)) - 1],
        "mean_generation_tps": _average(generation),
    }
