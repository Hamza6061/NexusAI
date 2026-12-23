"""Offline deletion, persistent roles, protected paths and durable quotas."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from nexusai import admin
from nexusai.core.account_policy import AccountQuotas
from nexusai.core.config import Settings
from nexusai.core.maintenance import MaintenanceBusy, maintenance_lock
from nexusai.infrastructure.repositories.account_store import (
    AccountMissing,
    AccountUnavailable,
    AdministrationConflict,
    SQLiteAccountStore,
    session_digest,
)
from nexusai.infrastructure.repositories.usage_store import SQLiteUsageLedger


def store(root: Path):
    return SQLiteAccountStore(root / "accounts" / "accounts.sqlite3")


def settings(root):
    return Settings(
        data_dir=root,
        private_accounts_enabled=True,
        tenant_workspaces_enabled=True,
        environment="production",
        usage_limits_enabled=True,
        administration_enabled=True,
    )


def test_legacy_schema_migrates_without_resetting_identity_or_session(tmp_path):
    path = tmp_path / "accounts.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE accounts(id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, created_at INTEGER NOT NULL);
            CREATE TABLE account_sessions(digest TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL);
            INSERT INTO accounts VALUES ('legacy','legacy@example.test','hash',10);
        """)
        db.execute(
            "INSERT INTO account_sessions VALUES (?,?,?)",
            (session_digest("A" * 43), "legacy", 200),
        )
    account_store = SQLiteAccountStore(path)
    original = account_store.get_account("legacy")
    assert original.email == "legacy@example.test" and original.role == "user"
    assert original.status == "active" and original.quotas.overrides() == {}
    assert account_store.active_account("A" * 43, 99) == original
    token = account_store.start_session(original.id, None, 100)
    assert account_store.active_account(token, 101) == original


def test_roles_and_controls_are_persistent(tmp_path):
    repo = store(tmp_path)
    owner = repo.register("admin@example.test", "hash", 1)
    user = repo.register("user@example.test", "hash", 2)
    token = repo.start_session(owner.id, None, 3)
    with pytest.raises(AdministrationConflict):
        repo.manage_account(owner.id, user.id, "suspend", 4)
    with maintenance_lock(tmp_path, exclusive=True):
        repo.operator_role(owner.id, "admin", 5)
    assert repo.active_account(token, 6) is None
    quotas = AccountQuotas(usage_requests_per_day=10, usage_cloud_calls_per_day=5)
    repo.manage_account(owner.id, user.id, "set_quotas", 7, quotas)
    assert store(tmp_path).get_account(user.id).quotas == quotas
    context = quotas.effective(Settings(usage_requests_per_day=3))
    assert context.usage_requests_per_day == 3
    assert context.usage_cloud_calls_per_day == 5
    assert (
        context.usage_global_budget_microusd == Settings().usage_global_budget_microusd
    )
    repo.manage_account(owner.id, user.id, "suspend", 8)
    with pytest.raises(AccountUnavailable):
        repo.start_session(user.id, None, 9)
    with pytest.raises(AdministrationConflict):
        repo.operator_role(user.id, "admin", 10)
    with maintenance_lock(tmp_path, exclusive=True):
        repo.operator_role(owner.id, "user", 11)
    assert store(tmp_path).get_account(owner.id).role == "user"


def test_deletion_requires_suspension_confirmation_and_preserves_other_data(tmp_path):
    repo = store(tmp_path)
    owner = repo.register("admin@example.test", "hash", 1)
    repo.operator_role(owner.id, "admin", 2)
    user = repo.register("user@example.test", "hash", 3)
    root = tmp_path / "tenants"
    directory = root / user.id
    directory.mkdir(parents=True)
    (directory / "private-data").write_text("private document")
    other = root / owner.id
    other.mkdir()
    (other / "keep").write_text("other tenant")
    ledger_path = tmp_path / "usage" / "usage.sqlite3"
    config = settings(tmp_path).model_copy(
        update={
            "usage_input_rate_microusd": 1_000_000,
            "usage_output_rate_microusd": 2_000_000,
            "usage_web_rate_microusd": 10_000,
            "usage_input_reservation_tokens": 1024,
        }
    )
    ledger = SQLiteUsageLedger(ledger_path, user.id, config)
    ledger.admit_request()
    ledger.reserve(
        {"instructions": "system", "input": "question", "max_output_tokens": 20}
    )
    with maintenance_lock(tmp_path, exclusive=True):
        with pytest.raises(AdministrationConflict):
            admin.delete_account(repo, tmp_path, user.id, confirmation=user.id)
        assert directory.exists()
        repo.manage_account(owner.id, user.id, "suspend", 4)
        with pytest.raises(ValueError):
            admin.delete_account(repo, tmp_path, user.id, confirmation="wrong")
        with pytest.raises(ValueError):
            admin.delete_account(repo, tmp_path, "../other", confirmation="../other")
        admin.delete_account(repo, tmp_path, user.id, confirmation=user.id)
    assert not directory.exists() and (other / "keep").read_text() == "other tenant"
    assert repo.credentials(user.email) is None
    with pytest.raises(AccountMissing):
        repo.get_account(user.id)
    monthly = ledger.deployment_summary()["monthly"]
    assert monthly["requests"] == 1
    assert monthly["cloud_calls"] == 1
    assert monthly["estimated_microusd"] == 1064
    assert [event["action"] for event in repo.audit()][:2] == [
        "delete_completed",
        "delete_started",
    ]
    found = repo.register(user.email, "new-hash", 10)
    assert found.id != user.id


def test_interrupted_deletion_is_retryable_and_never_reactivates(tmp_path, monkeypatch):
    repo = store(tmp_path)
    owner = repo.register("admin@example.test", "hash", 1)
    repo.operator_role(owner.id, "admin", 2)
    user = repo.register("user@example.test", "hash", 3)
    repo.manage_account(owner.id, user.id, "suspend", 4)
    path = tmp_path / "tenants" / user.id
    path.mkdir(parents=True)
    original = admin.shutil.rmtree

    def fail(_):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(admin.shutil, "rmtree", fail)
    with maintenance_lock(tmp_path, exclusive=True):
        with pytest.raises(OSError):
            admin.delete_account(repo, tmp_path, user.id, confirmation=user.id)
        assert repo.get_account(user.id).status == "deleting"
        with pytest.raises(AdministrationConflict):
            repo.manage_account(owner.id, user.id, "activate", 5)
        with pytest.raises(AccountUnavailable):
            repo.start_session(user.id, None, 6)
        monkeypatch.setattr(admin.shutil, "rmtree", original)
        admin.delete_account(repo, tmp_path, user.id, confirmation=user.id)
    assert not path.exists()


def test_maintenance_lock_and_symlink_rejection(tmp_path):
    with maintenance_lock(tmp_path, exclusive=False):
        with maintenance_lock(tmp_path, exclusive=False):
            with (
                pytest.raises(MaintenanceBusy),
                maintenance_lock(tmp_path, exclusive=True),
            ):
                pass
    repo = store(tmp_path)
    owner = repo.register("admin@example.test", "hash", 1)
    repo.operator_role(owner.id, "admin", 2)
    user = repo.register("user@example.test", "hash", 3)
    repo.manage_account(owner.id, user.id, "suspend", 4)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    root = tmp_path / "tenants"
    root.mkdir()
    (root / user.id).symlink_to(outside, target_is_directory=True)
    with maintenance_lock(tmp_path, exclusive=True):
        with pytest.raises(ValueError):
            admin.delete_account(repo, tmp_path, user.id, confirmation=user.id)
    assert (outside / "keep").exists()
    assert repo.get_account(user.id).status == "suspended"


def test_cli_roles_and_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr(admin, "Settings", lambda: settings(tmp_path))
    repo = store(tmp_path)
    user = repo.register("owner@example.test", "fake-hash", 1)
    with maintenance_lock(tmp_path, exclusive=False):
        assert admin.main(["promote", user.id]) == 1
    assert repo.get_account(user.id).role == "user"
    assert admin.main(["list"]) == 0
    assert admin.main(["promote", user.id]) == 0
    assert repo.get_account(user.id).role == "admin"
    assert admin.main(["delete", user.id, "--confirm", user.id]) == 1
    assert admin.main(["demote", user.id]) == 0
    assert repo.get_account(user.id).role == "user"
