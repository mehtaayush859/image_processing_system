"""Per-request observability for the REST app: request ID, server span, access log, metrics.

Pure ASGI (no ``BaseHTTPMiddleware``), outermost in the app, so it also sees requests that the
body limit or authentication refuse. Labels and attributes use the matched route *template*
(``/v1/assets/{asset_id}``), never the raw path: IDs in paths would make metrics unbounded and
would put identifiers on the unauthenticated /metrics endpoint.
"""

from __future__ import annotations

import time
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sightguard.logs import log_event
from sightguard.telemetry.context import request_scope
from sightguard.telemetry.metrics import REQUEST_SECONDS, REQUESTS
from sightguard.telemetry.tracing import mark_error, server_span

REQUEST_ID_HEADER: Final = b"x-request-id"
UNMATCHED: Final = "unmatched"  # no route: 404s for arbitrary paths share one label
OTHER_METHOD: Final = "_OTHER"  # OTel convention for methods outside the known set
_METHODS: Final = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_TRACE_HEADERS: Final = frozenset({b"traceparent", b"tracestate"})
TRANSPORT: Final = "rest"


def route_template(scope: Scope) -> str:
    """The path template the router matched (it records the route in ``scope``)."""
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) else UNMATCHED


class TelemetryMiddleware:
    def __init__(self, app: ASGIApp, *, trust_incoming_context: bool) -> None:
        self.app = app
        self.trust = trust_incoming_context

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope["method"] if scope["method"] in _METHODS else OTHER_METHOD
        carrier = {
            name.decode("latin-1"): value.decode("latin-1")
            for name, value in scope["headers"]
            if name in _TRACE_HEADERS
        }
        status = 500  # if the app raises before starting a response, the server sends a 500
        started = time.perf_counter()
        with (
            request_scope() as request_id,
            server_span(
                method,
                carrier,
                trust_incoming=self.trust,
                attributes={"http.request.method": method, "sightguard.request_id": request_id},
            ) as current,
        ):

            async def send_with_id(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    request_header = (REQUEST_ID_HEADER, request_id.encode())
                    message = {**message, "headers": [*message.get("headers", ()), request_header]}
                await send(message)

            try:
                await self.app(scope, receive, send_with_id)
            finally:
                route = route_template(scope)
                elapsed = time.perf_counter() - started
                current.update_name(f"{method} {route}")
                current.set_attribute("http.route", route)
                current.set_attribute("http.response.status_code", status)
                if status >= 500:
                    mark_error(current, str(status))
                REQUESTS.labels(TRANSPORT, route, str(status)).inc()
                REQUEST_SECONDS.labels(TRANSPORT, route).observe(elapsed)
                log_event(
                    "http_request",
                    method=method,
                    route=route,
                    status=status,
                    duration_ms=round(elapsed * 1000, 1),
                )
