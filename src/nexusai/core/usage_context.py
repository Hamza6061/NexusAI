"""Request-local cloud metering boundary, independent of HTTP and SQLite."""

from contextvars import ContextVar
from typing import Protocol


class CloudReservation(Protocol):
    def settle(self, response: object) -> None:
        """Reconcile a reservation with reliable provider usage."""
        ...


class CloudMeter(Protocol):
    def reserve(self, payload: dict[str, object]) -> CloudReservation:
        """Persist the attempt before allowing external inference."""
        ...


# ASGI middleware binds only an authenticated account. Context is copied
# into AnyIO worker threads and asyncio tasks, including streaming producers.
cloud_meter: ContextVar[CloudMeter | None] = ContextVar("cloud_meter", default=None)


def reserve_cloud_call(payload: dict[str, object]) -> CloudReservation | None:
    meter = cloud_meter.get()
    return meter.reserve(payload) if meter is not None else None
