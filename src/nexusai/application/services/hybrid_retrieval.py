"""Bounded lexical and semantic rank fusion."""

import re
from collections import Counter
from math import log1p
from unicodedata import normalize

from nexusai.core.exceptions import InvalidInputError
from nexusai.domain.interfaces.vector_store import SearchHit

CANDIDATE_MULTIPLIER = 4
MAX_CANDIDATES = 80

BM25_K1 = 1.2
BM25_B = 0.75

RRF_CONSTANT = 10
SEMANTIC_WEIGHT = 0.65
LEXICAL_WEIGHT = 0.35

_STOP_WORDS = frozenset(
    """
    a an and are as at be by for from how in is it of on or
    that the this to was were what which who will with
    """.split()
)


def candidate_limit(top_k: int) -> int:
    """Expand the dense shortlist within the candidate budget."""

    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
        raise InvalidInputError("Invalid retrieval limit.")

    return max(
        top_k,
        min(MAX_CANDIDATES, top_k * CANDIDATE_MULTIPLIER),
    )


def _tokenise(text: str) -> tuple[str, ...]:
    normalised = normalize("NFKC", text).casefold()

    return tuple(
        token
        for token in re.findall(r"[^\W_]+", normalised)
        if token not in _STOP_WORDS
    )


def _bm25_scores(
    terms: tuple[str, ...],
    hits: tuple[SearchHit, ...],
) -> tuple[float, ...]:
    """Compute BM25 scores within the dense candidate shortlist."""

    frequencies = [Counter(_tokenise(hit.chunk.text)) for hit in hits]

    lengths = [sum(frequency.values()) for frequency in frequencies]

    count = len(hits)
    average = max(1.0, sum(lengths) / count)

    inverse_frequencies = {}

    for term in terms:
        document_frequency = sum(term in frequency for frequency in frequencies)

        inverse_frequencies[term] = log1p(
            (count - document_frequency + 0.5) / (document_frequency + 0.5)
        )

    scores = []

    for frequency, length in zip(frequencies, lengths, strict=True):
        score = 0.0

        for term in terms:
            term_count = frequency[term]

            if not term_count:
                continue

            denominator = term_count + BM25_K1 * (
                1.0 - BM25_B + BM25_B * length / average
            )

            score += (
                inverse_frequencies[term] * term_count * (BM25_K1 + 1) / denominator
            )

        scores.append(score)

    return tuple(scores)


def rerank_candidates(
    query: str,
    hits: tuple[SearchHit, ...],
    *,
    top_k: int,
) -> tuple[SearchHit, ...]:
    """Fuse lexical and dense ranks without altering cosine scores."""

    candidate_limit(top_k)

    terms = tuple(sorted(set(_tokenise(query))))

    if not hits or not terms:
        return hits[:top_k]

    lexical_scores = _bm25_scores(terms, hits)

    lexical_order = sorted(
        (index for index, score in enumerate(lexical_scores) if score > 0.0),
        key=lambda index: (-lexical_scores[index], index),
    )

    if not lexical_order:
        return hits[:top_k]

    lexical_ranks = {index: rank for rank, index in enumerate(lexical_order, start=1)}

    def fusion_score(index: int) -> float:
        score = SEMANTIC_WEIGHT / (RRF_CONSTANT + index + 1)

        lexical_rank = lexical_ranks.get(index)

        if lexical_rank is not None:
            score += LEXICAL_WEIGHT / (RRF_CONSTANT + lexical_rank)

        return score

    ranked = sorted(
        range(len(hits)),
        key=lambda index: (-fusion_score(index), index),
    )

    return tuple(hits[index] for index in ranked[:top_k])
