"""Local conversation persistence and isolation."""

import pytest

from nexusai.core.exceptions import (
    ConversationConflictError,
    ConversationNotFoundError,
)
from nexusai.infrastructure.repositories.conversation_store import (
    SQLiteConversationStore,
    StoredTurn,
)


def test_conversation_persistence_and_isolation(tmp_path):
    database = tmp_path / "memory.sqlite3"
    first = SQLiteConversationStore(database)
    summary = first.create("owner-a", "Example")
    first.append(
        "owner-a",
        summary.id,
        0,
        StoredTurn("Question", "general", None, '{"answer":"Example"}', True),
    )

    reopened = SQLiteConversationStore(database)
    conversation = reopened.get("owner-a", summary.id)
    assert conversation.summary.revision == 1
    assert conversation.turns[0].question == "Question"
    assert reopened.list("owner-b") == ()
    with pytest.raises(ConversationNotFoundError):
        reopened.get("owner-b", summary.id)

    with pytest.raises(ConversationConflictError):
        reopened.append("owner-a", summary.id, 0, conversation.turns[0])

    reopened.rename("owner-a", summary.id, "Renamed")
    assert reopened.list("owner-a")[0].title == "Renamed"
    reopened.delete("owner-a", summary.id)
    with pytest.raises(ConversationNotFoundError):
        reopened.get("owner-a", summary.id)
    with pytest.raises(ConversationConflictError):
        reopened.append("owner-a", summary.id, 1, conversation.turns[0])


def test_clear_only_own_conversations(tmp_path):
    store = SQLiteConversationStore(tmp_path / "memory.sqlite3")
    store.create("owner-a", "First")
    store.create("owner-b", "Second")
    store.clear("owner-a")
    assert store.list("owner-a") == ()
    assert len(store.list("owner-b")) == 1
