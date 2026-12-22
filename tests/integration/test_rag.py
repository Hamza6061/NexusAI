"""Offline integration tests for the unified RAG engine."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest

from nexusai.application.services.grounded_context import (
    INSUFFICIENT_EVIDENCE,
    ContextPolicy,
)
from nexusai.application.services.rag import (
    UNVERIFIED_ANSWER,
    AnswerStatus,
)
from nexusai.bootstrap import create_rag_service
from nexusai.core.exceptions import (
    InvalidInputError,
    ModelUnavailableError,
)
from nexusai.domain.interfaces.language_model import (
    GenerationResult,
)


class FakeEmbedding:
    dimension = 3
    model_key = "integration-embedding@v1"

    def encode(self, texts):
        vectors = []

        for text in texts:
            if "rice" in text.lower():
                vectors.append((0.0, 1.0, 0.0))
            elif "unknown" in text.lower():
                vectors.append((0.0, 0.0, 1.0))
            else:
                vectors.append((1.0, 0.0, 0.0))

        return tuple(vectors)


class FakeLanguageModel:
    model_key = "integration-language-model@v1"

    def __init__(self):
        self.calls = []

        self.text = "Neural networks learn from training data [S1]."

    def generate(self, *, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))

        return GenerationResult(
            text=self.text,
            model_key=self.model_key,
            input_tokens=100,
            output_tokens=12,
            elapsed_ms=20.0,
            load_ms=0.0,
            tokens_per_second=50.0,
        )


@pytest.fixture
def model():
    return FakeLanguageModel()


@pytest.fixture
def rag(tmp_path, model):
    return create_rag_service(
        database_path=tmp_path / "knowledge.sqlite3",
        embedding_model=FakeEmbedding(),
        language_model=model,
    )


def register_documents(rag):
    first = rag.index_document(
        "ai.txt",
        b"Neural networks learn from training data.",
    )

    second = rag.index_document(
        "farm.txt",
        b"Rice cultivation requires irrigation.",
    )

    return first, second


def test_complete_rag_pipeline(rag, model):
    first, _ = register_documents(rag)

    result = rag.ask("How do neural networks learn?")

    assert result.answered
    assert result.status == AnswerStatus.ANSWERED
    assert result.citation_count == 1

    citation = result.citations[0]

    assert citation.citation == "[S1]"
    assert citation.filename == "ai.txt"
    assert citation.document_id == first.document.document_id
    assert citation.page_number == 1
    assert citation.start_offset == 0

    assert citation.end_offset == len("Neural networks learn from training data.")

    assert result.retrieval_ms >= 0
    assert result.context_ms >= 0
    assert result.elapsed_ms >= 0
    assert result.generation is not None
    assert result.generation.output_tokens == 12
    assert result.generation.tokens_per_second == 50.0

    assert len(model.calls) == 1
    assert result.answer not in repr(result)


def test_prompt_contains_exact_evidence(rag, model):
    register_documents(rag)

    rag.ask("Explain neural networks.")

    system_prompt, user_prompt = model.calls[0]

    decoded = json.loads(user_prompt)

    assert decoded["question"] == "Explain neural networks."

    assert decoded["sources"][0]["text"] == (
        "Neural networks learn from training data."
    )

    assert "return exactly" in system_prompt
    assert INSUFFICIENT_EVIDENCE in system_prompt


def test_empty_knowledge_abstains(rag, model):
    result = rag.ask("Explain neural networks.")

    assert result.status == AnswerStatus.INSUFFICIENT_EVIDENCE
    assert not result.answered
    assert result.answer == INSUFFICIENT_EVIDENCE
    assert not result.citations
    assert result.generation is None
    assert not model.calls


def test_low_similarity_abstains(rag, model):
    register_documents(rag)

    result = rag.ask("unknown subject")

    assert result.retrieved_count == 2
    assert result.selected_count == 0
    assert not result.answered
    assert not model.calls


def test_model_abstention(rag, model):
    register_documents(rag)

    model.text = INSUFFICIENT_EVIDENCE

    result = rag.ask("Explain neural networks.")

    assert result.status == AnswerStatus.INSUFFICIENT_EVIDENCE
    assert not result.citations
    assert result.generation is not None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Answer without citations.",
        "Unsupported claim [S999].",
        "Claim [S0].",
        "Claim [S01].",
        "Claim [s1].",
        "Claim [S 1].",
        "Claim [S1, S2].",
        "Claim [[S1]].",
        "Claim [S1",
        "Claim [S1] with [S99].",
        "[S1]",
        "Claim [123] [S1].",
    ],
)
def test_invalid_citations_rejected(rag, model, text):
    register_documents(rag)

    model.text = text

    result = rag.ask("Explain neural networks.")

    assert result.status == AnswerStatus.INVALID_CITATIONS
    assert result.answer == UNVERIFIED_ANSWER
    assert not result.answered
    assert not result.citations
    assert result.generation is not None


def test_duplicate_citations_removed(rag, model):
    register_documents(rag)

    model.text = "Networks learn [S1]. Training updates them [S1]."

    result = rag.ask("Explain neural networks.")

    assert result.answered
    assert result.citation_count == 1


def test_multiple_citations(tmp_path, model):
    service = create_rag_service(
        database_path=tmp_path / "knowledge.sqlite3",
        embedding_model=FakeEmbedding(),
        language_model=model,
        context_policy=ContextPolicy(min_score=0.0),
    )

    register_documents(service)

    model.text = "Evidence [S2] and [S1] and [S2]."

    result = service.ask("Explain neural networks.", top_k=2)

    assert result.answered
    assert result.citation_count == 2

    assert tuple(citation.citation for citation in result.citations) == ("[S2]", "[S1]")


def test_only_cited_evidence_returned(tmp_path, model):
    service = create_rag_service(
        database_path=tmp_path / "knowledge.sqlite3",
        embedding_model=FakeEmbedding(),
        language_model=model,
        context_policy=ContextPolicy(min_score=0.0),
    )

    register_documents(service)

    result = service.ask("Explain neural networks.", top_k=2)

    assert result.selected_count == 2
    assert result.citation_count == 1


def test_document_filter(rag, model):
    _, second = register_documents(rag)

    model.text = "Rice cultivation requires irrigation [S1]."

    result = rag.ask(
        "How is rice cultivated?",
        document_id=second.document.document_id,
        page_number=1,
    )

    assert result.answered
    assert result.citations[0].filename == "farm.txt"


def test_nonexistent_document(rag, model):
    register_documents(rag)

    result = rag.ask(
        "Explain neural networks.",
        document_id=uuid4(),
    )

    assert result.status == AnswerStatus.INSUFFICIENT_EVIDENCE
    assert not model.calls


def test_nonexistent_page(rag, model):
    register_documents(rag)

    result = rag.ask(
        "Explain neural networks.",
        page_number=99,
    )

    assert not result.answered
    assert not model.calls


@pytest.mark.parametrize(
    "question",
    [None, "", " ", 123, "x" * 1001, "\ud800"],
)
def test_invalid_question(rag, model, question):
    with pytest.raises(InvalidInputError):
        rag.ask(question)

    assert not model.calls


@pytest.mark.parametrize(
    "top_k",
    [0, -1, 21, True, 1.5, None],
)
def test_invalid_retrieval_limit(rag, top_k):
    with pytest.raises(InvalidInputError):
        rag.ask("Question", top_k=top_k)


@pytest.mark.parametrize(
    "document_id",
    ["invalid", 123, True],
)
def test_invalid_document_filter(rag, document_id):
    with pytest.raises(InvalidInputError):
        rag.ask("Question", document_id=document_id)


@pytest.mark.parametrize(
    "page",
    [0, -1, True, 1.5, "1"],
)
def test_invalid_page_filter(rag, page):
    with pytest.raises(InvalidInputError):
        rag.ask("Question", page_number=page)


def test_model_identity_mismatch(rag, model, monkeypatch):
    register_documents(rag)

    original = model.generate

    def invalid(**kwargs):
        return replace(
            original(**kwargs),
            model_key="unapproved-model",
        )

    monkeypatch.setattr(model, "generate", invalid)

    with pytest.raises(ModelUnavailableError):
        rag.ask("Explain neural networks.")


def test_invalid_provider_type(rag, model, monkeypatch):
    register_documents(rag)

    monkeypatch.setattr(
        model,
        "generate",
        lambda **kwargs: None,
    )

    with pytest.raises(ModelUnavailableError):
        rag.ask("Explain neural networks.")


def test_invalid_provider_text(rag, model, monkeypatch):
    register_documents(rag)

    original = model.generate

    monkeypatch.setattr(
        model,
        "generate",
        lambda **kwargs: replace(
            original(**kwargs),
            text=None,
        ),
    )

    with pytest.raises(ModelUnavailableError):
        rag.ask("Explain neural networks.")


def test_model_failure_propagates(rag, model, monkeypatch):
    register_documents(rag)

    def fail(**kwargs):
        raise ModelUnavailableError("Synthetic failure.")

    monkeypatch.setattr(model, "generate", fail)

    with pytest.raises(ModelUnavailableError):
        rag.ask("Explain neural networks.")


def test_default_language_model_factory(
    tmp_path,
    model,
    monkeypatch,
):
    from nexusai.infrastructure.llms import ollama

    monkeypatch.setattr(
        ollama,
        "OllamaLanguageModel",
        lambda **kwargs: model,
    )

    service = create_rag_service(
        database_path=tmp_path / "knowledge.sqlite3",
        embedding_model=FakeEmbedding(),
    )

    register_documents(service)

    assert service.ask("Explain neural networks.").answered


def test_duplicate_indexing(rag):
    content = b"Artificial intelligence"

    first = rag.index_document("original.txt", content)
    second = rag.index_document("duplicate.txt", content)

    assert second.reused
    assert second.document == first.document
