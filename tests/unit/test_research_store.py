"""Tests of isolated dated semantic research retention."""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from nexusai.core.exceptions import ResearchLimitError, StorageError
from nexusai.infrastructure.repositories import research_store
from nexusai.infrastructure.repositories.research_store import SQLiteResearchStore


def test_semantic_research_persistence(tmp_path):
    database = tmp_path / "research.sqlite3"
    storage = SQLiteResearchStore(database, "owner-a")
    identifier = storage.save("AI", '{"answer":"first"}', "model@v1", (1.0, 0.0))
    storage.save("Cooking", '{"answer":"second"}', "model@v1", (0.0, 1.0))
    reopened = SQLiteResearchStore(database, "owner-a")
    results = reopened.search("model@v1", (1.0, 0.0))
    assert len(results) == 1
    assert results[0].id == identifier
    assert results[0].score == pytest.approx(1.0)
    assert not reopened.search("model@v2", (1.0, 0.0))

    isolated = SQLiteResearchStore(database, "owner-b")
    assert not isolated.search("model@v1", (1.0, 0.0))
    isolated.clear()
    assert reopened.search("model@v1", (1.0, 0.0))
    reopened.clear()
    assert not reopened.search("model@v1", (1.0, 0.0))


def test_research_freshness(tmp_path):
    database = tmp_path / "research.sqlite3"
    storage = SQLiteResearchStore(database, "a")
    storage.save("AI", "{}", "m", (1.0, 0.0))
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE research_reports SET created_at = ?",
            ((datetime.now(UTC) - timedelta(days=31)).isoformat(),),
        )
    assert not storage.search("m", (1.0, 0.0))


def test_research_capacity(monkeypatch, tmp_path):
    monkeypatch.setattr(research_store, "MAX_REPORTS", 1)
    storage = SQLiteResearchStore(tmp_path / "research.sqlite3", "a")
    storage.ensure_capacity()
    storage.save("AI", "{}", "m", (1.0, 0.0))
    with pytest.raises(ResearchLimitError):
        storage.ensure_capacity()
    with pytest.raises(ResearchLimitError):
        storage.save("AI", "{}", "m", (1.0, 0.0))


@pytest.mark.parametrize("vector", [(0.0, 0.0), (2.0,), (float("nan"),), ()])
def test_reject_invalid_research_vectors(tmp_path, vector):
    storage = SQLiteResearchStore(tmp_path / "research.sqlite3", "a")
    with pytest.raises(StorageError):
        storage.save("AI", "{}", "m", vector)
