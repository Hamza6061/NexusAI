"""Offline private-pilot backup and isolated restore drill; never replace live data."""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent.parent
LOCK = ".account-maintenance.lock"
ACCOUNT_DB = "accounts/accounts.sqlite3"
MANIFEST = "manifest.json"
MAX_FILES = 20_000
MAX_BYTES = 10 * 1024**3
MAX_MANIFEST_BYTES = 16 * 1024**2
BLOCK = 1024**2
SUFFIX = ".nexusai-backup.zip"
COMPOSE = ["docker", "compose", "--env-file", ".env.deploy"]
DB_SUFFIXES = {".sqlite3", ".sqlite", ".db"}


@contextmanager
def offline_lock(source: Path) -> Iterator[None]:
    """Use the same advisory lock as the private ASGI server, without writing."""
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Backup source must be the private data directory.")
    descriptor = os.open(source / LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Invalid maintenance lock.")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def validate_path(name: str) -> None:
    if (
        not name
        or len(name.encode("utf-8")) > 2048
        or "\\" in name
        or ":" in name
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
        or any(part in {"", ".", ".."} for part in name.split("/"))
        or name == LOCK
    ):
        raise ValueError("Unsafe backup member path.")


def source_entries(root: Path, directory: Path) -> Iterator[tuple[str, Path]]:
    for path in sorted(directory.iterdir()):
        name = path.relative_to(root).as_posix()
        if name == LOCK:
            continue
        validate_path(name)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            yield from source_entries(root, path)
        elif stat.S_ISREG(mode):
            yield name, path
        else:
            raise ValueError("Refusing symlink or special file in backup source.")


def transfer(source: BinaryIO, target: BinaryIO, limit: int) -> tuple[int, str]:
    digest = sha256()
    count = 0
    while block := source.read(BLOCK):
        count += len(block)
        if count > limit:
            raise ValueError("Backup size limit exceeded.")
        digest.update(block)
        target.write(block)
    return count, digest.hexdigest()


def capture(source: Path, output: BinaryIO) -> None:
    """Create a streaming ZIP on stdout; lock prevents cooperating live writers."""
    with offline_lock(source):
        files = {}
        total = 0
        with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for name, path in source_entries(source, source):
                if len(files) >= MAX_FILES:
                    raise ValueError("Too many backup files.")
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(descriptor, "rb") as handle:
                    info = os.fstat(handle.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError("Refusing nonregular or hard-linked file.")
                    if info.st_size > MAX_BYTES - total:
                        raise ValueError("Backup size limit exceeded.")
                    with archive.open("data/" + name, "w", force_zip64=True) as member:
                        size, digest = transfer(handle, member, info.st_size)
                    if size != info.st_size:
                        raise ValueError("Source changed during capture.")
                    files[name] = {"size_bytes": size, "sha256": digest}
                    total += size
            if ACCOUNT_DB not in files:
                raise ValueError("Missing initialized private account database.")
            manifest = json.dumps(
                {
                    "schema_version": 1,
                    "created_at_utc": datetime.now(UTC).isoformat(),
                    "files": files,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            if len(manifest) > MAX_MANIFEST_BYTES:
                raise ValueError("Backup manifest too large.")
            archive.writestr(MANIFEST, manifest)


def regular_member(info: ZipInfo) -> bool:
    # ZIP writers may omit the Unix file-type bits. Never materialize link metadata.
    mode = info.external_attr >> 16
    return (
        info.filename == info.orig_filename
        and not info.is_dir()
        and stat.S_IFMT(mode) in {0, stat.S_IFREG}
        and not info.flag_bits & 1
    )


def manifest_files(archive: ZipFile) -> dict[str, dict]:
    entries = archive.infolist()
    names = [info.filename for info in entries]
    if (
        len(names) > MAX_FILES + 1
        or len(names) != len(set(names))
        or MANIFEST not in names
        or any(not regular_member(info) for info in entries)
    ):
        raise ValueError("Invalid backup members.")
    if archive.getinfo(MANIFEST).file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Backup manifest too large.")
    manifest = json.loads(archive.read(MANIFEST))
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("schema_version")) is not int
        or manifest["schema_version"] != 1
        or not isinstance(manifest.get("created_at_utc"), str)
        or not isinstance(manifest.get("files"), dict)
    ):
        raise ValueError("Unsupported backup manifest.")
    files = manifest["files"]
    if (
        ACCOUNT_DB not in files
        or len(files) > MAX_FILES
        or set(names) != {MANIFEST} | {"data/" + key for key in files}
    ):
        raise ValueError("Backup manifest does not match its members.")
    total = 0
    for name, entry in files.items():
        validate_path(name)
        if not isinstance(entry, dict) or set(entry) != {"size_bytes", "sha256"}:
            raise ValueError("Invalid backup manifest entry.")
        size = entry["size_bytes"]
        digest = entry["sha256"]
        if (
            type(size) is not int
            or not 0 <= size <= MAX_BYTES
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or archive.getinfo("data/" + name).file_size != size
        ):
            raise ValueError("Invalid backup member size or digest.")
        total += size
        if total > MAX_BYTES:
            raise ValueError("Backup size limit exceeded.")
    return files


def check_databases(root: Path, names: Iterator[str]) -> int:
    count = 0
    for name in names:
        database = root / name
        if database.suffix.lower() not in DB_SUFFIXES:
            continue
        with closing(
            sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as connection:
            connection.execute("PRAGMA trusted_schema=OFF")
            checks = connection.execute("PRAGMA integrity_check").fetchmany(2)
            if checks != [("ok",)]:
                raise ValueError("Restored SQLite integrity check failed.")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("Restored SQLite foreign key check failed.")
            if name == ACCOUNT_DB:
                connection.execute("SELECT COUNT(*) FROM accounts").fetchone()
                connection.execute("SELECT COUNT(*) FROM account_sessions").fetchone()
        count += 1
    return count


def verify_archive(backup: Path) -> tuple[int, int]:
    """Reconstruct files privately, compare hashes and open restored SQLite DBs."""
    with (
        TemporaryDirectory(prefix=".restore-drill-", dir=backup.parent) as temporary,
        ZipFile(backup, "r") as archive,
    ):
        root = Path(temporary)
        files = manifest_files(archive)
        for name, entry in files.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # No extractall, external path metadata or overwrites.
            descriptor = os.open(
                target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
            with (
                os.fdopen(descriptor, "wb") as output,
                archive.open("data/" + name, "r") as member,
            ):
                size, digest = transfer(member, output, entry["size_bytes"])
            if size != entry["size_bytes"] or digest != entry["sha256"]:
                raise ValueError("Restored backup fingerprint mismatch.")
        return len(files), check_databases(root, iter(files))


def private_directory(directory: Path, *, create: bool) -> Path:
    directory = directory.expanduser().absolute()
    if directory.is_symlink() or directory.resolve().is_relative_to(ROOT):
        raise ValueError("Choose a private backup directory outside the repository.")
    if create:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = directory.stat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Backup directory must be owner-only (0700).")
    return directory


def docker_text(command: list[str]) -> str:
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def app_source() -> tuple[str, str]:
    container = docker_text([*COMPOSE, "ps", "-q", "app"])
    if re.fullmatch(r"[0-9a-f]{12,64}", container) is None:
        raise ValueError("Start a single healthy private app before backup.")
    health = docker_text(
        ["docker", "inspect", "--format", "{{.State.Health.Status}}", container]
    )
    if health != "healthy":
        raise ValueError("Start a single healthy private app before backup.")
    image = docker_text(["docker", "inspect", "--format", "{{.Image}}", container])
    mounts = json.loads(
        docker_text(["docker", "inspect", "--format", "{{json .Mounts}}", container])
    )
    data = [row for row in mounts if row["Destination"] == "/app/data"]
    if len(data) != 1 or data[0]["Type"] != "volume":
        raise ValueError("Expected one managed application data volume.")
    volume = data[0]["Name"]
    if (
        re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", volume) is None
    ):
        raise ValueError("Invalid application image or volume identifier.")
    return image, volume


def run_docker(command: list[str], *, output: BinaryIO | None = None) -> None:
    subprocess.run(command, cwd=ROOT, stdout=output, check=True)


def backup_deployment(directory: Path) -> Path:
    directory = private_directory(directory, create=True)
    image, volume = app_source()
    with NamedTemporaryFile(
        prefix=".nexusai-capture-", dir=directory, delete=False
    ) as output:
        temporary = Path(output.name)
    try:
        with temporary.open("wb") as output:
            try:
                run_docker([*COMPOSE, "stop", "app"])
                run_docker(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--pull=never",
                        "--network=none",
                        "--read-only",
                        "--user=10001:10001",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges:true",
                        "--mount",
                        f"type=volume,source={volume},target=/source,readonly",
                        "--mount",
                        f"type=bind,source={Path(__file__).resolve()},target=/recovery.py,readonly",
                        "--entrypoint",
                        "python",
                        image,
                        "/recovery.py",
                        "capture",
                        "/source",
                    ],
                    output=output,
                )
                output.flush()
                os.fsync(output.fileno())
            finally:
                # Stop may have partially succeeded. Always attempt to recover service.
                run_docker(
                    [
                        *COMPOSE,
                        "up",
                        "-d",
                        "--no-deps",
                        "--no-build",
                        "--no-recreate",
                        "--wait",
                        "--wait-timeout",
                        "180",
                        "app",
                    ]
                )
        count, databases = verify_archive(temporary)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        destination = (
            directory / f"nexusai-{stamp}-{temporary.name.rsplit('-', 1)[-1]}{SUFFIX}"
        )
        # Publish exclusively after verification; never replace another backup.
        os.link(temporary, destination)
        with destination.open("rb") as handle:
            fingerprint = file_digest(handle, "sha256").hexdigest()
        print(
            f"PASS: restore drill verified {count} files and {databases} SQLite databases."
        )
        print(f"Backup: {destination}")
        print(f"Archive SHA-256: {fingerprint}")
        return destination
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    backup = commands.add_parser("backup", help="Stop, capture, restart and verify.")
    backup.add_argument("--directory", type=Path, required=True)
    verify = commands.add_parser("verify", help="Repeat an isolated restore drill.")
    verify.add_argument("archive", type=Path)
    internal = commands.add_parser("capture", help="Internal read-only capture.")
    internal.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "capture":
            capture(args.source, sys.stdout.buffer)
        elif args.action == "backup":
            backup_deployment(args.directory)
        else:
            archive = args.archive.expanduser().absolute()
            private_directory(archive.parent, create=False)
            info = archive.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("Backup archive must be a private regular file.")
            count, databases = verify_archive(archive)
            print(
                f"PASS: restore drill verified {count} files and {databases} SQLite databases."
            )
    except (
        BadZipFile,
        OSError,
        ValueError,
        sqlite3.Error,
        subprocess.SubprocessError,
        RuntimeError,
        KeyError,
        TypeError,
    ):
        # Never print database paths, account identities or archive member names.
        print(
            "Recovery operation failed. Check app health, free disk space, private "
            "permissions and backup integrity. No live data was restored.",
            file=sys.stderr,
        )
        if args.action == "backup":
            print(
                "If the app did not restart, run the documented recovery start command.",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
