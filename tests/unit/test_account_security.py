"""Password policy, account persistence and session rotation tests."""

import sqlite3
import stat
from contextlib import closing

import pytest
from pydantic import ValidationError

from nexusai.api.schemas.accounts import AccountCredentials
from nexusai.application.services.passwords import (
    hash_password,
    verify_password,
    verify_unknown_password,
)
from nexusai.infrastructure.repositories import account_store
from nexusai.infrastructure.repositories.account_store import (
    SESSION_SECONDS,
    AccountUnavailable,
    SQLiteAccountStore,
    session_digest,
)

PASSWORD = "a private long password!"


def test_password_hash_salted_and_verifiable():
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)
    assert first.startswith("scrypt-v1$")
    assert PASSWORD not in first
    assert first != second
    assert verify_password(PASSWORD, first)
    assert not verify_password(PASSWORD + " ", first)
    assert not verify_password(PASSWORD, "malformed")
    assert not verify_password("short", first)
    verify_unknown_password(PASSWORD)


@pytest.mark.parametrize("password", ["", "short", "x" * 129, "a" * 15 + "\ud800"])
def test_invalid_passwords(password):
    with pytest.raises(ValueError):
        hash_password(password)


@pytest.mark.parametrize(
    "email",
    [
        "bad",
        ".x@example.com",
        "x..y@example.com",
        "x@example",
        "x@a-.com",
        "x@example.com ",
    ],
)
def test_invalid_email(email):
    with pytest.raises(ValidationError):
        AccountCredentials(email=email, password=PASSWORD)


def test_account_credentials_normalise_only_email():
    credentials = AccountCredentials(email="User@Example.COM", password=PASSWORD + " ")
    assert credentials.email == "user@example.com"
    assert credentials.password.get_secret_value() == PASSWORD + " "
    assert PASSWORD not in repr(credentials)


def test_account_persistence_and_session_lifecycle(tmp_path):
    path = tmp_path / "private" / "accounts.sqlite3"
    store = SQLiteAccountStore(path)
    first = store.register("one@example.com", "fake-password-hash", 100)
    second = store.register("two@example.com", "other-password-hash", 100)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert first.id != second.id
    assert store.credentials("absent@example.com") is None
    assert store.credentials(first.email).account == first

    with pytest.raises(AccountUnavailable):
        store.register(first.email, "new-hash", 102)

    original = store.start_session(first.id, None, 100)
    assert session_digest(original) != original
    assert store.active_account(original, 101) == first

    reopened = SQLiteAccountStore(path)
    assert reopened.active_account(original, 102) == first
    replacement = reopened.start_session(first.id, None, 103)
    assert replacement != original
    assert reopened.active_account(original, 103) is None
    assert reopened.active_account(replacement, 103 + SESSION_SECONDS - 1) == first
    assert reopened.active_account(replacement, 103 + SESSION_SECONDS) is None

    token = store.start_session(second.id, replacement, 104)
    assert store.active_account(replacement, 104) is None
    assert store.active_account(token, 104) == second
    with closing(sqlite3.connect(path)) as db:
        digests = db.execute("SELECT digest FROM account_sessions").fetchall()
    assert digests == [(session_digest(token),)]
    assert token not in repr(digests)
    store.end_session(token)
    assert store.active_account(token, 105) is None

    for malformed in (None, "", "!" * 43, "a" * 44):
        assert session_digest(malformed) is None
        assert store.active_account(malformed, 105) is None
        store.end_session(malformed)


def test_account_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(account_store, "MAX_ACCOUNTS", 1)
    store = SQLiteAccountStore(tmp_path / "accounts.sqlite3")
    store.register("first@example.com", "test-hash", 0)
    with pytest.raises(AccountUnavailable):
        store.register("second@example.com", "other-hash", 1)
