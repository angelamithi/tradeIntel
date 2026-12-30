"""Correlation IDs, admission control, body size limit, access log, metrics and headers, as plain ASGI."""

import asyncio
import re
import time
from uuid import uuid4

import structlog
from opentelemetry.trace import Span
from prometheus_client import Counter, Histogram
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import telemetry
from app.core.context import client_ip, correlation_id

log = structlog.get_logger("http")
_PHOTO_PATH = re.compile(r"^/api/v1/surveys/[0-9a-f-]{36}/photos/[0-9a-f-]{36}$")
_DOCUMENT_PATH = "/api/v1/documents"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# Labelled by route template, never by path, tenant or user, to keep cardinality low.
REQUESTS = Counter("ti_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram(
    "ti_http_request_seconds",
    "HTTP request duration",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2.5, 5, 10),
)

SHED = Counter("ti_http_requests_shed_total", "Requests refused because the process was busy")


class _TooLarge(HTTPException):
    """An HTTPException, because FastAPI turns any other error raised while reading a body into a 400."""

    def __init__(self) -> None:
        super().__init__(413, "The request is too large")


class RequestMiddleware:
    """Admits at most `max_concurrency` requests at a time per process; the rest wait without using a thread.

    A request keeps its database connection between the guard and the endpoint, and each of these needs a
    thread. If more requests were admitted than there are connections, waiting requests could occupy every
    thread while the holders of connections wait for one. So the limit must not exceed the pool size.
    """

    def __init__(
        self, app: ASGIApp, max_body: int, max_photo: int, max_concurrency: int, queue_timeout: float
    ) -> None:
        self.app = app
        self.max_body = max_body
        self.max_photo = max_photo
        self.slots = asyncio.Semaphore(max_concurrency)
        self.queue_timeout = queue_timeout

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"].startswith(("/health", "/internal")):
            # Asked every few seconds by machines. Their traces would hide the others.
            await self._handle(scope, receive, send, None)
            return
        with telemetry.span(f"http {scope['method']}") as current:
            await self._handle(scope, receive, send, current)

    async def _handle(self, scope: Scope, receive: Receive, send: Send, current: Span | None) -> None:
        headers = Headers(scope=scope)
        supplied = headers.get("x-correlation-id", "")
        cid = supplied if _VALID_ID.match(supplied) else uuid4().hex
        correlation_id.set(cid)
        client_ip.set(scope["client"][0] if scope.get("client") else "")
        started = time.perf_counter()
        status = 500
        response_started = False
        received = 0
        max_body = self.max_body
        if _PHOTO_PATH.match(scope["path"]) or scope["path"] == _DOCUMENT_PATH:
            max_body = self.max_photo

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > max_body:
                raise _TooLarge
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                out = MutableHeaders(scope=message)
                out["X-Correlation-ID"] = cid
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "no-referrer"
                out["Cache-Control"] = "no-store"
                # Downloads bring a stricter policy of their own.
                if not scope["path"].startswith("/api/v1/docs") and "content-security-policy" not in out:
                    out["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            await send(message)

        try:
            length = headers.get("content-length", "0")
            if length.isdigit() and int(length) > max_body:
                raise _TooLarge
            if scope["path"] == "/health/live":
                # Being busy is not being dead.
                await self.app(scope, limited_receive, send_with_headers)
            else:
                async with asyncio.timeout(self.queue_timeout):
                    await self.slots.acquire()
                try:
                    await self.app(scope, limited_receive, send_with_headers)
                finally:
                    self.slots.release()
        except TimeoutError:
            if response_started:
                raise
            SHED.inc()
            await _error(503, "overloaded", "The service is busy. Try again shortly", cid)(
                scope, receive, send_with_headers
            )
        except _TooLarge:
            await _error(413, "payload_too_large", "The request is too large", cid)(
                scope, receive, send_with_headers
            )
        except Exception:
            log.exception("unhandled_error")
            if response_started:
                raise
            await _error(500, "internal_error", "Something went wrong", cid)(
                scope, receive, send_with_headers
            )
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            elapsed = time.perf_counter() - started
            if current:
                # The template, because a path can hold an ID and a query a name.
                current.update_name(f"{scope['method']} {route}")
                current.set_attribute("http.response.status_code", status)
                current.set_attribute("ti.correlation_id", cid)
            REQUESTS.labels(scope["method"], route, status).inc()
            LATENCY.labels(scope["method"], route).observe(elapsed)
            if not route.startswith(("/health", "/internal")):
                log.info(
                    "request",
                    method=scope["method"],
                    route=route,
                    status_code=status,
                    ms=round(elapsed * 1000, 1),
                )


def _error(status: int, code: str, detail: str, cid: str) -> JSONResponse:
    return JSONResponse(
        {
            "type": f"urn:tradeintel:problem:{code}",
            "title": detail,
            "status": status,
            "detail": detail,
            "code": code,
            "correlation_id": cid,
        },
        status,
        media_type="application/problem+json",
    )
