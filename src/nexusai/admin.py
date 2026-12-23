"""Local operator commands for role management and offline account deletion."""

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path
from time import time
from uuid import UUID

from nexusai.core.config import Settings
from nexusai.core.maintenance import MaintenanceBusy, maintenance_lock
from nexusai.infrastructure.repositories.account_store import (
    AccountMissing,
    AdministrationConflict,
    SQLiteAccountStore,
)


def canonical_id(value: str) -> str:
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError(
            "Use the exact account ID shown by the list command."
        ) from None
    if parsed.version != 4 or parsed.hex != value:
        raise ValueError("Use the exact 32-character account ID.")
    return value


def delete_account(
    store: SQLiteAccountStore, data_dir: Path, identifier: str, *, confirmation: str
) -> None:
    """Only call with the exclusive maintenance lock held."""
    identifier = canonical_id(identifier)
    if confirmation != identifier:
        raise ValueError("Deletion confirmation must match the account ID exactly.")
    tenants = data_dir / "tenants"
    target = tenants / identifier
    # Do not follow a redirected tenant root or an unexpected tenant path.
    if tenants.is_symlink() or target.is_symlink():
        raise ValueError("Unexpected symlink in tenant storage; inspect manually.")
    if (tenants.exists() and not tenants.is_dir()) or (
        target.exists() and not target.is_dir()
    ):
        raise ValueError("Unexpected tenant storage type; inspect manually.")
    store.begin_deletion(identifier, int(time()))
    if target.exists():
        shutil.rmtree(target)
    store.finish_deletion(identifier, int(time()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    subcommands.add_parser("list", help="List private test accounts")
    for command in ("promote", "demote", "delete"):
        subparser = subcommands.add_parser(command)
        subparser.add_argument("account_id")
        if command == "delete":
            subparser.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)

    try:
        settings = Settings()
        if not settings.administration_enabled:
            raise ValueError(
                "Enable private administration in the deployment configuration."
            )
        with maintenance_lock(settings.data_dir, exclusive=True):
            store = SQLiteAccountStore(
                settings.data_dir / "accounts" / "accounts.sqlite3"
            )
            if args.action == "list":
                for account in store.list_accounts():
                    print(account.id, account.role, account.status, account.email)
            elif args.action == "delete":
                delete_account(
                    store, settings.data_dir, args.account_id, confirmation=args.confirm
                )
                print("Account identity and tenant files deleted.")
            else:
                account = store.operator_role(
                    canonical_id(args.account_id),
                    "admin" if args.action == "promote" else "user",
                    int(time()),
                )
                print(f"Account role changed to {account.role}; sessions revoked.")
    except (AccountMissing, AdministrationConflict):
        print("Account missing or operation not permitted.", file=sys.stderr)
        return 1
    except (MaintenanceBusy, OSError, ValueError, sqlite3.Error):
        # Do not print provider credentials or raw configuration exceptions.
        print(
            "Maintenance failed. Stop all private servers, verify configuration, "
            "account ID, confirmation and storage permissions, then retry.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
