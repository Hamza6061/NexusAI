"""Regression tests for the offline wheel payload check."""

import importlib.util
import tempfile
import unittest
import warnings
from pathlib import Path
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_wheel.py"
SPEC = importlib.util.spec_from_file_location("nexusai_ci_wheel", SCRIPT)
assert SPEC and SPEC.loader
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


class TestWheelValidation(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "src"
        self.wheel = self.root / "nexusai-0.1.0-py3-none-any.whl"
        self.files = {}
        for name in checker.REQUIRED_SOURCE | {"nexusai/api/web/admin.css"}:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = b"sample contents"
            path.write_bytes(data)
            self.files[name] = data
        self.metadata = {
            f"nexusai-0.1.0.dist-info/{name}": b"metadata"
            for name in checker.REQUIRED_METADATA
        }

    def build(self, files):
        with ZipFile(self.wheel, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)

    def test_complete_wheel(self):
        self.build(self.files | self.metadata)
        self.assertEqual(checker.verify_wheel(self.wheel, self.source), len(self.files))

    def test_missing_browser_asset(self):
        files = self.files | self.metadata
        del files["nexusai/api/web/admin.css"]
        self.build(files)
        with self.assertRaisesRegex(ValueError, "missing expected"):
            checker.verify_wheel(self.wheel, self.source)

    def test_modified_browser_asset(self):
        self.build(
            self.files | self.metadata | {"nexusai/api/web/admin.js": b"changed"}
        )
        with self.assertRaisesRegex(ValueError, "differs from checkout"):
            checker.verify_wheel(self.wheel, self.source)

    def test_unexpected_payload(self):
        for name in ("private.db", "nexusai/private.json", "nexusai/../secret.txt"):
            with self.subTest(name=name):
                self.build(self.files | self.metadata | {name: b"unexpected"})
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    checker.verify_wheel(self.wheel, self.source)

    def test_duplicate_entry(self):
        self.build(self.files | self.metadata)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with ZipFile(self.wheel, "a") as archive:
                archive.writestr("nexusai/api/web/admin.js", b"duplicate")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            checker.verify_wheel(self.wheel, self.source)

    def test_missing_metadata(self):
        files = self.files | self.metadata
        del files["nexusai-0.1.0.dist-info/RECORD"]
        self.build(files)
        with self.assertRaisesRegex(ValueError, "missing wheel metadata"):
            checker.verify_wheel(self.wheel, self.source)
