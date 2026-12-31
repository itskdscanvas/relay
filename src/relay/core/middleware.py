import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

import structlog
from fastapi import Request, Response
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from relay.core.metrics import Metrics
from relay.core.problems import problem_response

log = structlog.stdlib.get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
UNMATCHED_ROUTE = "unmatched"

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "style-src 'self'",
        "script-src 'self'",
        "font-src 'self'",
        "img-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)

type ErrorHandler = Callable[[Request, Exception], Awaitable[Response]]


def route_template(scope: Scope) -> str:
    """The route pattern, such as /keys/{key_id}. Raw URLs never reach logs or metrics."""
    route = scope.get("route")
    if route is None and "endpoint" in scope:
        return str(scope["root_path"])  # a mounted app, such as /static
    template = getattr(route, "path_format", None) or getattr(route, "path", None)
    return template if isinstance(template, str) and template else UNMATCHED_ROUTE


class RequestContextMiddleware:
    """Gives each request an ID, records its outcome and handles unexpected errors.

    Unexpected errors are handled here rather than by Starlette's outermost handler, so that
    their responses carry the request ID too.
    """

    def __init__(
        self, app: ASGIApp, *, on_unexpected_error: ErrorHandler, metrics: Metrics
    ) -> None:
        self._app = app
        self._metrics = metrics
        self._on_unexpected_error = on_unexpected_error

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status = 0

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_id)
        except Exception as error:
            log.exception("request_failed", route=route_template(scope))
            if status:
                raise  # The response already started, so the connection has to be dropped.
            response = await self._on_unexpected_error(Request(scope), error)
            await response(scope, receive, send_with_id)
        finally:
            seconds = time.perf_counter() - started
            method, route = scope["method"], route_template(scope)
            self._metrics.observe(method=method, route=route, status=status, seconds=seconds)
            log.info(
                "request",
                method=method,
                route=route,
                status=status,
                duration_ms=round(seconds * 1000, 1),
            )
            structlog.contextvars.clear_contextvars()


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, https_only: bool, docs_path: str | None) -> None:
        self._app = app
        self._docs_path = docs_path
        self._headers = {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        }
        if https_only:
            self._headers["Strict-Transport-Security"] = "max-age=31536000"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path: str = scope["path"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers[name] = value
                # The interactive API docs load their assets from a CDN. They are off in production.
                if path != self._docs_path:
                    headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
                headers.setdefault(
                    "Cache-Control", "no-cache" if path.startswith("/static/") else "no-store"
                )
            await send(message)

        await self._app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Refuses oversized bodies, including chunked ones that declare no length.

    The body is read here, up to the limit, and replayed to the app. Raising from inside
    `receive` instead would be swallowed by FastAPI's body parser and turned into a 400.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self._max_bytes:
            await self._refuse(scope, receive, send)
            return

        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > self._max_bytes:
                await self._refuse(scope, receive, send)
                return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self._app(scope, replay, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = problem_response(
            Request(scope),
            status=413,
            code="payload-too-large",
            detail=f"The request body may be at most {self._max_bytes} bytes.",
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)
