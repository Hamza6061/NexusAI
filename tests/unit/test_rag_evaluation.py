"""Deterministic evaluation metric tests."""

from dataclasses import replace
from uuid import uuid4

import pytest

from nexusai.application.services.grounded_context import (
    INSUFFICIENT_EVIDENCE,
    EvidenceSource,
)
from nexusai.application.services.rag import (
    AnswerStatus,
    GenerationMetrics,
    RagResult,
)
from nexusai.application.services.rag_evaluation import (
    EvaluationCase,
    evaluate_case,
    retrieval_metrics,
    summarise,
)


def test_perfect_retrieval():
    metrics = retrieval_metrics(
        ("a", "b"),
        ("a", "b"),
        k=2,
    )

    assert metrics.precision == 1
    assert metrics.recall == 1
    assert metrics.reciprocal_rank == 1
    assert metrics.hit_at_one == 1


def test_partial_retrieval():
    metrics = retrieval_metrics(
        ("irrelevant", "a", "other"),
        ("a", "b"),
        k=3,
    )

    assert metrics.precision == pytest.approx(1 / 3)
    assert metrics.recall == 0.5
    assert metrics.reciprocal_rank == 0.5
    assert metrics.hit_at_one == 0


def test_duplicate_documents_do_not_inflate_metrics():
    metrics = retrieval_metrics(
        ("a", "a", "a"),
        ("a", "b"),
        k=3,
    )

    assert metrics.precision == pytest.approx(1 / 3)
    assert metrics.recall == 0.5


def test_no_relevant_retrieval():
    metrics = retrieval_metrics(
        ("a", "b"),
        ("c",),
        k=2,
    )

    assert metrics.precision == 0
    assert metrics.recall == 0
    assert metrics.reciprocal_rank == 0
    assert metrics.hit_at_one == 0


def test_empty_retrieval():
    metrics = retrieval_metrics((), ("a",), k=3)

    assert metrics.recall == 0
    assert metrics.precision == 0


def test_retrieval_limit():
    metrics = retrieval_metrics(
        ("a", "b", "c"),
        ("c",),
        k=2,
    )

    assert metrics.recall == 0


@pytest.mark.parametrize("k", [0, -1, True, None, 1.5])
def test_invalid_k(k):
    with pytest.raises(ValueError):
        retrieval_metrics(("a",), ("a",), k=k)


def test_missing_reference():
    with pytest.raises(ValueError):
        retrieval_metrics(("a",), (), k=1)


@pytest.fixture
def sample():
    identity = uuid4()

    source = EvidenceSource(
        source_id="S1",
        document_id=identity,
        chunk_id=uuid4(),
        filename="farm.txt",
        page_number=1,
        start_offset=0,
        end_offset=19,
        score=0.9,
        text="Irrigation interval",
    )

    result = RagResult(
        status=AnswerStatus.ANSWERED,
        answer="Irrigation occurs every 3 days [S1].",
        citations=(source,),
        retrieved_count=1,
        retrieved_document_ids=(identity,),
        selected_count=1,
        retrieval_ms=2.0,
        context_ms=1.0,
        elapsed_ms=100.0,
        generation=GenerationMetrics(
            model_key="test-model",
            input_tokens=100,
            output_tokens=10,
            elapsed_ms=97.0,
            load_ms=0.0,
            tokens_per_second=50.0,
        ),
    )

    case = EvaluationCase(
        case_id="farm_1",
        question="How often is irrigation performed?",
        relevant_documents=("farm.txt",),
        required_phrases=(("3 days", "three days"),),
        forbidden_phrases=("999 days",),
    )

    return case, result, {identity: "farm.txt"}


def test_correct_answer(sample):
    case, result, documents = sample

    score = evaluate_case(case, result, documents, top_k=1)

    assert score.passed
    assert score.phrase_match
    assert score.source_match
    assert score.generation_tps == 50.0


def test_alternative_phrase(sample):
    case, result, documents = sample

    result = replace(
        result,
        answer="Every three days [S1].",
    )

    assert evaluate_case(case, result, documents, top_k=1).passed


@pytest.mark.parametrize(
    "answer",
    [
        "Every 13 days [S1].",
        "Every 4 days [S1].",
        "Every 3 days or 999 days [S1].",
    ],
)
def test_incorrect_answer(sample, answer):
    case, result, documents = sample

    score = evaluate_case(
        case,
        replace(result, answer=answer),
        documents,
        top_k=1,
    )

    assert not score.passed
    assert not score.phrase_match


def test_wrong_source(sample):
    case, result, documents = sample

    result = replace(
        result,
        citations=(replace(result.citations[0], filename="wrong.txt"),),
    )

    score = evaluate_case(case, result, documents, top_k=1)

    assert not score.passed
    assert not score.source_match


def test_unanswerable_abstention(sample):
    _, result, documents = sample

    case = EvaluationCase(
        case_id="unknown",
        question="Unknown question",
        relevant_documents=(),
    )

    result = replace(
        result,
        status=AnswerStatus.INSUFFICIENT_EVIDENCE,
        answer=INSUFFICIENT_EVIDENCE,
        citations=(),
        generation=None,
    )

    score = evaluate_case(case, result, documents, top_k=1)

    assert score.passed
    assert score.retrieval is None
    assert score.phrase_match is None
    assert score.generation_tps is None


def test_unsupported_answer_detected(sample):
    _, result, documents = sample

    case = EvaluationCase(
        case_id="unknown",
        question="Unknown question",
        relevant_documents=(),
    )

    score = evaluate_case(case, result, documents, top_k=1)

    assert not score.passed


def test_invalid_citations_not_counted_as_abstention(sample):
    _, result, documents = sample

    case = EvaluationCase(
        case_id="unknown",
        question="Unknown question",
        relevant_documents=(),
    )

    result = replace(
        result,
        status=AnswerStatus.INVALID_CITATIONS,
        citations=(),
    )

    score = evaluate_case(case, result, documents, top_k=1)

    assert not score.passed

    summary = summarise((score,))

    assert summary["invalid_citation_rate"] == 1.0
    assert summary["abstention_rate"] == 0.0
    assert summary["recall_at_k"] is None


def test_summary_metrics(sample):
    case, result, documents = sample

    first = evaluate_case(case, result, documents, top_k=1)

    second = replace(
        first,
        latency_ms=300.0,
        passed=False,
    )

    summary = summarise((first, second))

    assert summary["cases"] == 2
    assert summary["passed"] == 1
    assert summary["pass_rate"] == 0.5
    assert summary["mean_latency_ms"] == 200.0
    assert summary["p50_latency_ms"] == 200.0
    assert summary["p95_latency_ms"] == 300.0
    assert summary["mrr_at_k"] == 1.0
    assert summary["abstention_rate"] is None


def test_empty_summary():
    with pytest.raises(ValueError):
        summarise(())
