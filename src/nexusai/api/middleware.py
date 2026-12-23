"""Request tracing and observability middleware."""

import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexusai.core.operations_metrics import OperationsMetrics, http_group

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
RESPONSE_TIME_HEADER = "X-Response-Time-MS"


def build_trace_headers(
    request_id: str,
    started_at: float,
) -> dict[str, str]:
    """Build request correlation and response timing headers."""

    elapsed_ms = (perf_counter() - started_at) * 1000

    return {
        REQUEST_ID_HEADER: request_id,
        RESPONSE_TIME_HEADER: f"{elapsed_ms:.3f}",
    }


class RequestTracingMiddleware:
    """Trace HTTP requests without inspecting sensitive content."""

    def __init__(self, app: ASGIApp, metrics: OperationsMetrics | None = None) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        started_at = perf_counter()

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["request_started_at"] = started_at

        status_code: int | None = None
        completed = False
        group = http_group(scope["path"])

        async def send_with_trace(message: Message) -> None:
            nonlocal status_code, completed

            if message["type"] == "http.response.start":
                status_code = message["status"]

                headers = MutableHeaders(scope=message)

                headers.update(
                    build_trace_headers(
                        request_id,
                        started_at,
                    )
                )

            await send(message)
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                completed = True

        try:
            await self.app(
                scope,
                receive,
                send_with_trace,
            )
        finally:
            duration_ms = (perf_counter() - started_at) * 1000

            if self.metrics is not None and group is not None:
                self.metrics.record_http(group, status_code, completed, duration_ms)

            route_template = getattr(
                scope.get("route"),
                "path",
                "<unmatched>",
            )

            logger.info(
                "HTTP request: request_id=%s method=%s "
                "route=%s status=%s duration_ms=%.3f",
                request_id,
                scope["method"],
                route_template,
                status_code,
                duration_ms,
            )
