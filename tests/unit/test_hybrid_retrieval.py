"""Tests for bounded hybrid rank fusion."""

from uuid import uuid4

import pytest

from nexusai.application.services.hybrid_retrieval import (
    candidate_limit,
    rerank_candidates,
)
from nexusai.core.exceptions import InvalidInputError
from nexusai.domain.entities.document_chunk import DocumentChunk
from nexusai.domain.interfaces.vector_store import SearchHit


def make_hit(text, score):
    return SearchHit(
        chunk=DocumentChunk(
            document_id=uuid4(),
            page_number=1,
            chunk_number=1,
            start_offset=0,
            text=text,
        ),
        score=score,
    )


@pytest.mark.parametrize(
    "top_k,expected",
    [(1, 4), (5, 20), (20, 80), (100, 100)],
)
def test_candidate_limits(top_k, expected):
    assert candidate_limit(top_k) == expected


@pytest.mark.parametrize(
    "top_k",
    [0, -1, True, 1.5, None],
)
def test_invalid_candidate_limit(top_k):
    with pytest.raises(InvalidInputError):
        candidate_limit(top_k)


def test_exact_identifier_reranking():
    first = make_hit("General equipment inventory.", 0.85)
    second = make_hit("Equipment maintenance records.", 0.82)
    exact = make_hit("Equipment reference QZX-718.", 0.76)

    hits = rerank_candidates(
        "QZX-718",
        (first, second, exact),
        top_k=1,
    )

    assert hits == (exact,)
    assert hits[0].score == 0.76


def test_cosine_scores_preserved():
    hits = (
        make_hit("Neural network experiments.", 0.91),
        make_hit("Atlas experiment reference.", 0.75),
    )

    result = rerank_candidates("Atlas", hits, top_k=2)

    assert result[0] == hits[1]

    assert {hit.chunk.chunk_id: hit.score for hit in result} == {
        hit.chunk.chunk_id: hit.score for hit in hits
    }


def test_empty_candidates():
    assert rerank_candidates("AI", (), top_k=5) == ()


def test_no_lexical_match_preserves_semantic_ranking():
    hits = (
        make_hit("Neural networks.", 0.9),
        make_hit("Gradient descent.", 0.7),
    )

    assert rerank_candidates("unknown", hits, top_k=2) == hits


def test_stop_word_query_preserves_semantic_ranking():
    hits = (
        make_hit("Training data.", 0.9),
        make_hit("Evaluation data.", 0.8),
    )

    assert rerank_candidates("the and", hits, top_k=1) == hits[:1]


def test_unicode_normalisation():
    normal = make_hit("Equipment information.", 0.9)
    relevant = make_hit("Reference ABC-123.", 0.8)

    assert rerank_candidates(
        "ＡＢＣ-１２３",
        (normal, relevant),
        top_k=1,
    ) == (relevant,)


def test_deterministic_ranking():
    hits = (
        make_hit("Atlas data.", 0.9),
        make_hit("Atlas training.", 0.8),
    )

    first = rerank_candidates("Atlas", hits, top_k=2)
    second = rerank_candidates("Atlas", hits, top_k=2)

    assert first == second
