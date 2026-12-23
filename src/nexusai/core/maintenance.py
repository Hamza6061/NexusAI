"""Coordinate local offline account maintenance with the ASGI server."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class MaintenanceBusy(RuntimeError):
    """An incompatible process holds the private deployment lock."""


@contextmanager
def maintenance_lock(data_dir: Path, *, exclusive: bool) -> Iterator[None]:
    # All private-account ASGI lifespans hold a shared lock. The operator CLI
    # must acquire the exclusive lock before changing roles or deleting data.
    # The lock is advisory: all processes must use this code and the same volume.
    import fcntl

    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(
        data_dir / ".account-maintenance.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
        0o600,
    )
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MaintenanceBusy(
                "Stop the private server before maintenance."
            ) from None
        yield
    finally:
        os.close(fd)
