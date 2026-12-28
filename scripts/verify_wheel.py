"""Check a NexusAI wheel against the source tree without installing or extracting it."""

import argparse
from pathlib import Path
from zipfile import BadZipFile, ZipFile

REQUIRED_SOURCE = {
    "nexusai/__init__.py",
    "nexusai/api/main.py",
    "nexusai/api/web/index.html",
    "nexusai/api/web/landing.html",
    "nexusai/api/web/landing.css",
    "nexusai/api/web/workspace.js",
    "nexusai/api/web/admin.html",
    "nexusai/api/web/admin.js",
    "nexusai/agent_evaluation.py",
}
REQUIRED_METADATA = {"METADATA", "WHEEL", "RECORD"}
ALLOWED_METADATA = REQUIRED_METADATA | {"top_level.txt", "LICENSE", "licenses/LICENSE"}


def source_files(root: Path) -> dict[str, Path]:
    package = root / "nexusai"
    paths = list(package.rglob("*.py"))
    paths.extend(
        path
        for path in (package / "api" / "web").glob("*")
        if path.is_file() and path.suffix in {".html", ".css", ".js"}
    )
    result = {
        path.relative_to(root).as_posix(): path
        for path in paths
        if "__pycache__" not in path.parts
    }
    if not REQUIRED_SOURCE <= result.keys():
        raise ValueError("Expected NexusAI source files are missing.")
    return result


def verify_wheel(wheel: Path, source_root: Path) -> int:
    """Require exact source/assets, ordinary wheel metadata and no extra payload."""
    expected = source_files(source_root)
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate wheel entries.")
        entries = set(names)
        missing = expected.keys() - entries
        if missing:
            raise ValueError(
                "Wheel is missing expected source files or browser assets."
            )
        metadata = entries - expected.keys()
        roots = {name.split("/", 1)[0] for name in metadata}
        if len(roots) != 1:
            raise ValueError("Unexpected wheel payload or metadata roots.")
        root = roots.pop()
        if not root.startswith("nexusai-") or not root.endswith(".dist-info"):
            raise ValueError("Unexpected wheel metadata directory.")
        if not all(name.startswith(root + "/") for name in metadata):
            raise ValueError("Unexpected wheel metadata entry.")
        suffixes = {name.removeprefix(root + "/") for name in metadata}
        if not REQUIRED_METADATA <= suffixes <= ALLOWED_METADATA:
            raise ValueError("Unexpected or missing wheel metadata.")
        for name, path in expected.items():
            if archive.read(name) != path.read_bytes():
                raise ValueError(
                    "Packaged source or browser asset differs from checkout."
                )
        if archive.testzip() is not None:
            raise ValueError("Wheel CRC validation failed.")
    return len(expected)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel_directory", type=Path)
    parser.add_argument("--source-root", type=Path, default=Path("src"))
    args = parser.parse_args()
    wheels = sorted(args.wheel_directory.glob("*.whl"))
    if len(wheels) != 1:
        parser.error("Expected exactly one newly built wheel.")
    try:
        count = verify_wheel(wheels[0], args.source_root)
    except (BadZipFile, OSError, ValueError):
        parser.exit(1, "Wheel validation failed. Check the wheel and checkout.\n")
    print(f"PASS: verified {count} packaged Python and browser files.")


if __name__ == "__main__":
    main()
