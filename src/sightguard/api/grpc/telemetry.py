"""Per-call observability for gRPC: request ID, server span, access log, metrics.

Installed as the first interceptor, so it wraps whatever handler the auth interceptor returns,
refusals included. Method names come from the client: only known ones become labels, anything
else is ``unknown`` (bounded metrics). Unary calls only; streaming health checks pass through.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from typing import Final, Protocol, cast, override

import grpc

from sightguard.logs import log_event
from sightguard.telemetry.context import request_scope
from sightguard.telemetry.metrics import REQUEST_SECONDS, REQUESTS
from sightguard.telemetry.tracing import mark_error, server_span

REQUEST_ID_KEY: Final = "x-request-id"
UNKNOWN_METHOD: Final = "unknown"
TRANSPORT: Final = "grpc"
_TRACE_KEYS: Final = frozenset({"traceparent", "tracestate"})


class _StatusReader(Protocol):
    """``ServicerContext.code()`` exists at runtime (grpc docs, experimental API) but is missing
    from the type stubs. It is None until a status is set."""

    def code(self) -> grpc.StatusCode | None: ...


class TelemetryInterceptor(grpc.ServerInterceptor):
    def __init__(self, known_methods: Collection[str], *, trust_incoming_context: bool) -> None:
        self.known = frozenset(known_methods)
        self.trust = trust_incoming_context

    @override
    def intercept_service[Req, Resp](
        self,
        continuation: Callable[[grpc.HandlerCallDetails], grpc.RpcMethodHandler[Req, Resp] | None],
        handler_call_details: grpc.HandlerCallDetails,
    ) -> grpc.RpcMethodHandler[Req, Resp] | None:
        handler = continuation(handler_call_details)
        if handler is None or handler.unary_unary is None:
            return handler
        method = handler_call_details.method
        route = method if method in self.known else UNKNOWN_METHOD
        carrier = {
            k: v
            for k, v in (handler_call_details.invocation_metadata or ())
            if k in _TRACE_KEYS and isinstance(v, str)
        }
        behaviour, trust = handler.unary_unary, self.trust

        def observed(request: Req, context: grpc.ServicerContext) -> Resp:
            started = time.perf_counter()
            finished = False
            with (
                request_scope() as request_id,
                server_span(
                    route,
                    carrier,
                    trust_incoming=trust,
                    attributes={
                        "rpc.system": "grpc",
                        "rpc.method": route,
                        "sightguard.request_id": request_id,
                    },
                ) as current,
            ):
                context.send_initial_metadata(((REQUEST_ID_KEY, request_id),))
                try:
                    response = behaviour(request, context)
                    finished = True
                    return response
                finally:
                    # abort() sets the code before raising; any other exception is UNKNOWN.
                    code = cast("_StatusReader", context).code() or (
                        grpc.StatusCode.OK if finished else grpc.StatusCode.UNKNOWN
                    )
                    elapsed = time.perf_counter() - started
                    current.set_attribute("rpc.grpc.status_code", code.value[0])
                    if code is not grpc.StatusCode.OK:
                        mark_error(current, code.name.lower())
                    REQUESTS.labels(TRANSPORT, route, code.name).inc()
                    REQUEST_SECONDS.labels(TRANSPORT, route).observe(elapsed)
                    log_event(
                        "grpc_request",
                        method=route,
                        code=code.name,
                        duration_ms=round(elapsed * 1000, 1),
                    )

        return cast(
            "grpc.RpcMethodHandler[Req, Resp]",
            grpc.unary_unary_rpc_method_handler(
                observed,
                request_deserializer=handler.request_deserializer,
                response_serializer=handler.response_serializer,
            ),
        )
