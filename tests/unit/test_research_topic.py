"""Regression coverage for acronym-aware research retrieval."""

from nexusai.api.research import (
    expand_research_acronyms,
    search_saved_topics,
    topic_vector,
)
from nexusai.application.services.document_embedding import DocumentEmbeddingService
from nexusai.infrastructure.repositories.research_store import SQLiteResearchStore


class TopicEmbedding:
    model_key = "research-topic-test@v1"
    dimension = 3

    def encode(self, texts):
        vectors = []
        for text in texts:
            if "retrieval-augmented generation" in text:
                vectors.append((1.0, 0.0, 0.0))
            elif "RAG" in text:
                vectors.append((0.0, 1.0, 0.0))
            else:
                vectors.append((0.0, 0.0, 1.0))
        return tuple(vectors)


def test_research_acronyms_are_bounded_and_case_sensitive():
    assert expand_research_acronyms("RAG and LLMs") == (
        "retrieval-augmented generation and large language models"
    )
    assert expand_research_acronyms("A rag, RAGGED, and UNKNOWN") == (
        "A rag, RAGGED, and UNKNOWN"
    )


def test_research_topic_vector_matches_full_term():
    embedding = DocumentEmbeddingService(TopicEmbedding())
    assert topic_vector(embedding, "Explain RAG.") == topic_vector(
        embedding, "Explain retrieval-augmented generation."
    )


def test_saved_research_acronym_and_legacy_vectors(tmp_path):
    embedding = DocumentEmbeddingService(TopicEmbedding())
    store = SQLiteResearchStore(tmp_path / "research.sqlite3", "owner")
    current = store.save(
        "Explain RAG.",
        "{}",
        embedding.model.model_key,
        topic_vector(embedding, "Explain RAG."),
    )
    legacy = store.save(
        "What is RAG?",
        "{}",
        embedding.model.model_key,
        (0.0, 1.0, 0.0),
    )
    results = search_saved_topics(store, embedding, "Explain RAG.")
    assert {report.id for report in results} == {current, legacy}
    assert len(results) == 2
    assert not search_saved_topics(store, embedding, "Rice cultivation")
    assert len(search_saved_topics(store, embedding, "Explain RAG.", limit=1)) == 1
