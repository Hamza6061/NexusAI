"""Fail-closed access boundary for a private, single-owner deployment."""

import asyncio
import base64
from collections import deque
from hmac import compare_digest
from math import ceil
from time import monotonic
from typing import Final
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexusai.api.schemas.vision import MAX_VISION_BODY_BYTES
from nexusai.application.services.document_validation import DEFAULT_MAX_DOCUMENT_SIZE
from nexusai.core.config import Settings

SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
DEFAULT_BODY_BYTES: Final = 64 * 1024
BODY_TIMEOUT_SECONDS: Final = 30
OWNER: Final = b"nexus"


class RequestBudget:
    """Rolling limits for admitted HTTP mutations, local to one worker."""

    def __init__(self, minute: int, day: int, inflight: int) -> None:
        self._minute = minute
        self._day = day
        self._max_inflight = inflight
        self._recent: deque[float] = deque()
        self._daily: deque[float] = deque()
        self._inflight = 0

    def admit(self, now: float) -> int | None:
        while self._recent and now - self._recent[0] >= 60:
            self._recent.popleft()
        while self._daily and now - self._daily[0] >= 86400:
            self._daily.popleft()

        if len(self._daily) >= self._day:
            return max(1, ceil(86400 - (now - self._daily[0])))
        if len(self._recent) >= self._minute:
            return max(1, ceil(60 - (now - self._recent[0])))
        if self._inflight >= self._max_inflight:
            return 2

        self._recent.append(now)
        self._daily.append(now)
        self._inflight += 1
        return None

    def release(self) -> None:
        self._inflight -= 1


def _owner_authenticated(headers: Headers, expected: bytes) -> bool:
    values = headers.getlist("authorization")
    if len(values) != 1 or len(values[0]) > 512:
        return False
    scheme, separator, encoded = values[0].partition(" ")
    if not separator or scheme.lower() != "basic":
        return False
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except ValueError:
        return False
    username, separator_bytes, password = decoded.partition(b":")
    valid_owner = compare_digest(username, OWNER)
    valid_token = compare_digest(password, expected)
    return bool(separator_bytes) and valid_owner and valid_token


async def _reject(
    scope: Scope,
    receive: Receive,
    send: Send,
    status: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> None:
    response = JSONResponse(
        {"code": code, "message": message},
        status_code=status,
        headers=headers,
    )
    await response(scope, receive, send)


def _body_limit(path: str) -> int:
    # Trailing slash redirects are subject to the same size and rate policy.
    path = path.rstrip("/")
    if path == "/api/v1/documents":
        return DEFAULT_MAX_DOCUMENT_SIZE
    if path == "/api/v1/vision":
        return MAX_VISION_BODY_BYTES
    return DEFAULT_BODY_BYTES


class PrivateDeploymentMiddleware:
    """Authenticate all production HTTP routes, including legacy endpoints.

    This is a private owner gate, not an account or tenant system. It relies
    on a trusted TLS terminator or direct HTTPS and exactly one worker.
    """

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.origin = settings.deployment_origin
        self.authority = urlsplit(self.origin).netloc if self.origin else ""
        self.token = (
            settings.deployment_token.get_secret_value().encode("ascii")
            if settings.deployment_token is not None
            else b""
        )
        self.budget = RequestBudget(
            settings.deployment_requests_per_minute,
            settings.deployment_requests_per_day,
            settings.deployment_max_inflight,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secured_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["Cache-Control"] = "no-store"
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["X-Frame-Options"] = "DENY"
                response_headers["Referrer-Policy"] = "no-referrer"
                if scope["scheme"] == "https":
                    response_headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        if not self.origin or not self.token:
            await _reject(
                scope,
                receive,
                secured_send,
                503,
                "deployment_unconfigured",
                "Private deployment access is not configured.",
            )
            return

        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        if (
            scope["scheme"] != "https"
            or len(hosts) != 1
            or hosts[0].lower() != self.authority
        ):
            await _reject(
                scope,
                receive,
                secured_send,
                403,
                "invalid_origin",
                "Use the configured HTTPS origin.",
            )
            return

        method = scope["method"]
        origins = headers.getlist("origin")
        fetch_sites = headers.getlist("sec-fetch-site")
        if (
            len(origins) > 1
            or (bool(origins) and origins[0] != self.origin)
            or len(fetch_sites) > 1
            or (bool(fetch_sites) and fetch_sites[0] in {"cross-site", "same-site"})
            or (method not in SAFE_METHODS and origins != [self.origin])
        ):
            await _reject(
                scope,
                receive,
                secured_send,
                403,
                "invalid_origin",
                "Request origin is not permitted.",
            )
            return

        if not _owner_authenticated(headers, self.token):
            await _reject(
                scope,
                receive,
                secured_send,
                401,
                "authentication_required",
                "Private NexusAI access requires owner authentication.",
                headers={
                    "WWW-Authenticate": 'Basic realm="NexusAI private", charset="UTF-8"'
                },
            )
            return

        scope.setdefault("state", {})["deployment_authenticated"] = True
        if method in SAFE_METHODS:
            await self.app(scope, receive, secured_send)
            return

        # No awaits between admission and increment; all operations occur on
        # the worker's event loop. No per-IP identities are trusted.
        retry = self.budget.admit(monotonic())
        if retry is not None:
            await _reject(
                scope,
                receive,
                secured_send,
                429,
                "request_limit",
                "Request limit reached. Try again later.",
                headers={"Retry-After": str(retry)},
            )
            return

        try:
            await self._bounded_request(scope, receive, secured_send, headers)
        finally:
            self.budget.release()

    async def _bounded_request(
        self, scope: Scope, receive: Receive, send: Send, headers: Headers
    ) -> None:
        maximum = _body_limit(scope["path"])
        lengths = headers.getlist("content-length")
        declared: int | None = None
        if lengths:
            value = lengths[0]
            if (
                len(lengths) != 1
                or not value.isascii()
                or not value.isdecimal()
                or len(value) > 12
            ):
                await _reject(
                    scope,
                    receive,
                    send,
                    400,
                    "invalid_length",
                    "Invalid request length.",
                )
                return
            declared = int(value)
            if declared > maximum:
                await _reject(
                    scope,
                    receive,
                    send,
                    413,
                    "body_too_large",
                    "Request body is too large.",
                )
                return

        body = bytearray()
        try:
            async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > maximum:
                        await _reject(
                            scope,
                            receive,
                            send,
                            413,
                            "body_too_large",
                            "Request body is too large.",
                        )
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await _reject(
                scope, receive, send, 408, "body_timeout", "Request body timed out."
            )
            return

        if declared is not None and declared != len(body):
            await _reject(
                scope, receive, send, 400, "invalid_length", "Invalid request length."
            )
            return

        # Replay only the bounded body; after it is consumed, forward real
        # disconnect events, including during server-sent event streams.
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                data = bytes(body)
                body.clear()
                return {"type": "http.request", "body": data, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
