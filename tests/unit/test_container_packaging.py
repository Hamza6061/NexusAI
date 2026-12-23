"""Offline tests for Docker model preparation and credential helpers."""

import importlib.util
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import MagicMock, patch

PATH = Path(__file__).resolve().parents[2] / "deploy" / "container.py"
SPEC = importlib.util.spec_from_file_location("nexusai_container_tools", PATH)
assert SPEC and SPEC.loader
container = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(container)


class TestContainerPackaging(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def model_and_lock(self):
        model = self.directory / "model"
        model.mkdir()
        (model / "weights").write_bytes(b"model")
        lock = self.directory / "lock.json"
        lock.write_text(
            json.dumps(
                {
                    "revision": container.REVISION,
                    "files": {
                        "weights": {
                            "size_bytes": 5,
                            "sha256": sha256(b"model").hexdigest(),
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        return model, lock

    def test_verified_model_files(self):
        model, lock = self.model_and_lock()
        container.verify_model(model, lock)
        (model / "weights").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            container.verify_model(model, lock)

    def test_stage_model_excludes_unlisted_files(self):
        model, lock = self.model_and_lock()
        (model / "private.txt").write_text("not model data", encoding="utf-8")
        target = self.directory / "staged"
        container.stage_model(model, target, lock)
        self.assertEqual([p.name for p in target.iterdir()], ["weights"])
        container.stage_model(model, target, lock)
        self.assertEqual((target / "weights").read_bytes(), b"model")

    def test_private_secret_creation(self):
        directory = self.directory / "secrets"
        token = "A" * 43
        container.write_secret("owner_token", token, directory)
        container.write_secret("openai_key", "dummy-test-key", directory)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / "owner_token").stat().st_mode & 0o777, 0o444)
        self.assertEqual(
            container.read_credentials(directory), (token, "dummy-test-key")
        )
        with self.assertRaises(FileExistsError):
            container.write_secret("owner_token", "B" * 43, directory)
        self.assertEqual(container.read_credentials(directory)[0], token)

    def test_invalid_secret(self):
        container.write_secret("owner_token", "short", self.directory)
        container.write_secret("openai_key", "dummy", self.directory)
        with self.assertRaisesRegex(ValueError, "credentials"):
            container.read_credentials(self.directory)

    def test_owner_auth_header(self):
        self.assertEqual(container.authorization("token"), "Basic bmV4dXM6dG9rZW4=")

    def test_runtime_requires_nonroot_uid(self):
        with (
            patch.object(container.os, "getuid", return_value=0),
            self.assertRaisesRegex(ValueError, "10001"),
        ):
            container.run(["python"])

    def test_authenticated_loopback_probe(self):
        connection = MagicMock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = b'{"status":"ok"}'
        with (
            patch.object(container, "read_credentials", return_value=("token", "key")),
            patch.object(
                container.http.client, "HTTPConnection", return_value=connection
            ),
            patch.dict(
                container.os.environ, {"NEXUSAI_DEPLOYMENT_ORIGIN": "https://localhost"}
            ),
        ):
            container.health()
        connection.request.assert_called_once_with(
            "GET",
            "/health",
            headers={
                "Host": "localhost",
                "X-Forwarded-Proto": "https",
                "Authorization": "Basic bmV4dXM6dG9rZW4=",
            },
        )
        connection.close.assert_called_once()

    def test_health_probe_rejects_unauthorized_response(self):
        connection = MagicMock()
        connection.getresponse.return_value.status = 401
        with (
            patch.object(container, "read_credentials", return_value=("token", "key")),
            patch.object(
                container.http.client, "HTTPConnection", return_value=connection
            ),
            patch.dict(
                container.os.environ, {"NEXUSAI_DEPLOYMENT_ORIGIN": "https://localhost"}
            ),
            self.assertRaisesRegex(ValueError, "liveness"),
        ):
            container.health()
        connection.close.assert_called_once()
