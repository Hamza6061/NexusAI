"""Private backup integrity, offline lock, and recovery orchestration tests."""

import fcntl
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "recovery.py"
SPEC = importlib.util.spec_from_file_location("nexusai_recovery", SCRIPT)
assert SPEC and SPEC.loader
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / recovery.LOCK).touch(mode=0o600)
        database = self.source / recovery.ACCOUNT_DB
        database.parent.mkdir()
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE accounts(id TEXT PRIMARY KEY);
                CREATE TABLE account_sessions(account_id TEXT);
                INSERT INTO accounts VALUES('synthetic-account');
                """
            )
        (self.source / "tenants").mkdir()
        (self.source / "tenants" / "index.faiss").write_bytes(b"synthetic index")
        self.backup = self.root / "backup.zip"

    def create_backup(self):
        with self.backup.open("wb") as output:
            recovery.capture(self.source, output)

    def rewrite(self, modify):
        with ZipFile(self.backup) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        modify(contents)
        with ZipFile(self.backup, "w") as archive:
            for name, data in contents.items():
                archive.writestr(name, data)

    def test_round_trip_preserves_bytes_and_checks_sqlite(self):
        self.create_backup()
        self.assertEqual(recovery.verify_archive(self.backup), (2, 1))
        with ZipFile(self.backup) as archive:
            names = archive.namelist()
            self.assertNotIn("data/" + recovery.LOCK, names)
            self.assertEqual(
                archive.read("data/tenants/index.faiss"), b"synthetic index"
            )
        self.assertFalse(list(self.root.glob(".restore-drill-*")))
        self.assertEqual(
            (self.source / "tenants" / "index.faiss").read_bytes(), b"synthetic index"
        )

    def test_lock_rejects_running_application(self):
        with (self.source / recovery.LOCK).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                recovery.capture(self.source, io.BytesIO())

    def test_refuses_symlink(self):
        (self.source / "outside").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "symlink"):
            recovery.capture(self.source, io.BytesIO())

    def test_refuses_hard_link(self):
        os.link(self.source / "tenants" / "index.faiss", self.source / "linked-index")
        with self.assertRaisesRegex(ValueError, "hard-linked"):
            recovery.capture(self.source, io.BytesIO())

    def test_missing_account_database(self):
        (self.source / recovery.ACCOUNT_DB).unlink()
        with self.assertRaisesRegex(ValueError, "account database"):
            recovery.capture(self.source, io.BytesIO())

    def test_same_size_tampering_detected(self):
        self.create_backup()
        self.rewrite(
            lambda contents: contents.update(
                {"data/tenants/index.faiss": b"x" * len(b"synthetic index")}
            )
        )
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            recovery.verify_archive(self.backup)
        self.assertFalse(list(self.root.glob(".restore-drill-*")))

    def test_path_traversal_refused_even_if_manifest_matches(self):
        self.create_backup()

        def modify(contents):
            manifest = json.loads(contents["manifest.json"])
            manifest["files"]["../escaped"] = manifest["files"].pop(
                "tenants/index.faiss"
            )
            contents["data/../escaped"] = contents.pop("data/tenants/index.faiss")
            contents["manifest.json"] = json.dumps(manifest).encode()

        self.rewrite(modify)
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            recovery.verify_archive(self.backup)
        self.assertFalse((self.root / "escaped").exists())

    def test_unlisted_member_refused(self):
        self.create_backup()
        self.rewrite(lambda contents: contents.update({"extra": b"unexpected"}))
        with self.assertRaisesRegex(ValueError, "does not match"):
            recovery.verify_archive(self.backup)

    def test_link_archive_metadata_refused(self):
        self.create_backup()
        with ZipFile(self.backup, "a") as archive:
            link = ZipInfo("data/link")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            archive.writestr(link, "/tmp")
        with self.assertRaisesRegex(ValueError, "Invalid backup members"):
            recovery.verify_archive(self.backup)

    def test_corrupt_sqlite_rejected_after_hash_check(self):
        (self.source / recovery.ACCOUNT_DB).write_bytes(b"not a database")
        self.create_backup()
        with self.assertRaises(sqlite3.Error):
            recovery.verify_archive(self.backup)
        self.assertFalse(list(self.root.glob(".restore-drill-*")))

    def test_size_limit_refuses_restoration(self):
        self.create_backup()
        with (
            patch.object(recovery, "MAX_BYTES", 1),
            self.assertRaisesRegex(ValueError, "size"),
        ):
            recovery.verify_archive(self.backup)

    def test_private_directory_refuses_world_readable_folder(self):
        target = self.root / "public"
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            recovery.private_directory(target, create=False)

    def test_backup_orchestration_uses_isolated_readonly_helper(self):
        target = self.root / "backups"
        commands = []

        def run(command, *, output=None):
            commands.append(command)
            if output is not None:
                recovery.capture(self.source, output)

        with (
            patch.object(
                recovery, "app_source", return_value=("image-id", "data-volume")
            ),
            patch.object(recovery, "run_docker", side_effect=run),
            patch("builtins.print"),
        ):
            backup = recovery.backup_deployment(target)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertTrue(backup.name.endswith(recovery.SUFFIX))
        self.assertEqual(recovery.verify_archive(backup), (2, 1))
        self.assertEqual(len(commands), 3)
        self.assertEqual(commands[0][-2:], ["stop", "app"])
        self.assertIn("--network=none", commands[1])
        self.assertIn("--read-only", commands[1])
        self.assertIn("--pull=never", commands[1])
        self.assertIn(
            "type=volume,source=data-volume,target=/source,readonly", commands[1]
        )
        self.assertIn("--no-recreate", commands[2])
        self.assertFalse(list(target.glob(".nexusai-capture-*")))

    def test_capture_failure_still_attempts_restart_and_does_not_publish(self):
        target = self.root / "backups"
        calls = []

        def run(command, *, output=None):
            calls.append(command)
            if output is not None:
                output.write(b"partial backup")
                raise subprocess.CalledProcessError(1, command)

        with (
            patch.object(
                recovery, "app_source", return_value=("image-id", "data-volume")
            ),
            patch.object(recovery, "run_docker", side_effect=run),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            recovery.backup_deployment(target)
        self.assertEqual(len(calls), 3)
        self.assertIn("--no-recreate", calls[-1])
        self.assertEqual(list(target.iterdir()), [])

    def test_capture_streamed_to_stdout(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "capture", str(self.source)],
            stdout=subprocess.PIPE,
            check=True,
        )
        self.backup.write_bytes(result.stdout)
        self.assertEqual(recovery.verify_archive(self.backup), (2, 1))

    def test_restart_failure_does_not_publish_archive(self):
        target = self.root / "backups"

        def run(command, *, output=None):
            if output is not None:
                recovery.capture(self.source, output)
            elif "up" in command:
                raise subprocess.CalledProcessError(1, command)

        with (
            patch.object(
                recovery, "app_source", return_value=("image-id", "data-volume")
            ),
            patch.object(recovery, "run_docker", side_effect=run),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            recovery.backup_deployment(target)
        self.assertEqual(list(target.iterdir()), [])

    def test_discovers_actual_managed_volume_from_running_container(self):
        image_id = "sha256:" + "1" * 64
        mounts = json.dumps(
            [
                {"Destination": "/app/data", "Type": "volume", "Name": "private_data"},
                {"Destination": "/run/secrets", "Type": "bind"},
            ]
        )
        with patch.object(
            recovery,
            "docker_text",
            side_effect=["a" * 64, "healthy", image_id, mounts],
        ):
            self.assertEqual(recovery.app_source(), (image_id, "private_data"))

    def test_rejects_unhealthy_source(self):
        with (
            patch.object(recovery, "docker_text", side_effect=["a" * 64, "unhealthy"]),
            self.assertRaisesRegex(ValueError, "healthy"),
        ):
            recovery.app_source()
