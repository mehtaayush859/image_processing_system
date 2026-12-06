"""gRPC API (sightguard.v1.ImageService). Auth is enforced by an interceptor, deny-by-default:
a method absent from METHOD_SCOPES and PUBLIC_METHODS is refused."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Final, NoReturn, cast, override

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc

from sightguard.api.errors import GRPC_STATUS
from sightguard.auth import Scope
from sightguard.config import Settings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging import (
    Axis,
    Flip,
    Grayscale,
    Op,
    Resize,
    Rotate,
    Thumbnail,
    TransformSpec,
)
from sightguard.logs import configure_logging, log_event
from sightguard.service import ImageService
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc

TRANSPORT: Final = "grpc"
ERROR_CODE_KEY: Final = "sightguard-error-code"
SERVICE_NAME: Final = pb.DESCRIPTOR.services_by_name["ImageService"].full_name
METHOD_SCOPES: Final = {f"/{SERVICE_NAME}/Transform": Scope.TRANSFORM}
PUBLIC_METHODS: Final = frozenset({"/grpc.health.v1.Health/Check", "/grpc.health.v1.Health/Watch"})
ENVELOPE_BYTES = 64 * 1024


def abort(context: grpc.ServicerContext, err: SightGuardError) -> NoReturn:
    context.set_trailing_metadata(((ERROR_CODE_KEY, err.code.value),))
    context.abort(GRPC_STATUS[err.code], err.message)


def _denied[Req, Resp](err: SightGuardError) -> grpc.RpcMethodHandler[Req, Resp]:
    def handler(_request: Req, context: grpc.ServicerContext) -> NoReturn:
        abort(context, err)

    return cast("grpc.RpcMethodHandler[Req, Resp]", grpc.unary_unary_rpc_method_handler(handler))


class AuthInterceptor(grpc.ServerInterceptor):
    def __init__(self, service: ImageService) -> None:
        self.service = service

    @override
    def intercept_service[Req, Resp](
        self,
        continuation: Callable[[grpc.HandlerCallDetails], grpc.RpcMethodHandler[Req, Resp] | None],
        handler_call_details: grpc.HandlerCallDetails,
    ) -> grpc.RpcMethodHandler[Req, Resp] | None:
        method = handler_call_details.method
        if method in PUBLIC_METHODS:
            return continuation(handler_call_details)
        scope = METHOD_SCOPES.get(method)
        if scope is None:  # deny by default, even for methods that exist but have no scope
            return _denied(SightGuardError(ErrorCode.PERMISSION_DENIED, "method not allowed"))
        metadata = dict(handler_call_details.invocation_metadata or ())
        header = metadata.get("authorization")
        try:
            principal = self.service.authorize(
                header if isinstance(header, str) else None, scope, TRANSPORT
            )
        except SightGuardError as err:
            return _denied(err)
        log_event("grpc_authorized", method=method, key_id=principal.key_id)
        return continuation(handler_call_details)


def _to_op(op: pb.Op) -> Op:
    match op.WhichOneof("kind"):
        case "flip" if op.flip.axis == pb.Flip.AXIS_HORIZONTAL:
            return Flip(Axis.HORIZONTAL)
        case "flip" if op.flip.axis == pb.Flip.AXIS_VERTICAL:
            return Flip(Axis.VERTICAL)
        case "rotate":
            return Rotate(op.rotate.degrees_cw)
        case "grayscale":
            return Grayscale()
        case "resize":
            return Resize(op.resize.width, op.resize.height)
        case _:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "unknown or incomplete op")


def to_spec(request: pb.TransformRequest) -> TransformSpec:
    thumb = None
    if request.HasField("thumbnail"):
        t = request.thumbnail
        default = Thumbnail()
        thumb = Thumbnail(t.max_width or default.max_width, t.max_height or default.max_height)
    return TransformSpec(ops=tuple(_to_op(op) for op in request.ops), thumbnail=thumb)


class ImageServiceServicer(pb_grpc.ImageServiceServicer):
    def __init__(self, service: ImageService) -> None:
        self.service = service

    @override
    def Transform(
        self, request: pb.TransformRequest, context: grpc.ServicerContext
    ) -> pb.TransformResponse:
        metadata = dict(context.invocation_metadata() or ())
        header = metadata.get("authorization")
        try:
            # The interceptor already checked; re-derive the principal here (defence in depth).
            principal = self.service.keys.authenticate(header if isinstance(header, str) else None)
            result = self.service.transform(principal, request.image, to_spec(request), TRANSPORT)
        except SightGuardError as err:
            abort(context, err)
        return pb.TransformResponse(
            image=result.image,
            thumbnail=result.thumbnail or b"",
            width=result.width,
            height=result.height,
        )


def create_server(
    settings: Settings, service: ImageService | None = None
) -> tuple[grpc.Server, int]:
    """Build (not start) the server. Returns it with the bound port."""
    svc = service or ImageService(settings)
    limits = settings.limits
    options = [
        ("grpc.max_receive_message_length", limits.max_bytes + ENVELOPE_BYTES),
        # Worst case: an incompressible RGBA PNG at the pixel limit, plus a thumbnail.
        ("grpc.max_send_message_length", 4 * limits.max_pixels + 2 * ENVELOPE_BYTES),
    ]
    server = grpc.server(
        ThreadPoolExecutor(max_workers=limits.max_concurrency * 2),
        interceptors=[AuthInterceptor(svc)],
        options=options,
        maximum_concurrent_rpcs=limits.max_concurrency * 8,
    )
    pb_grpc.add_ImageServiceServicer_to_server(ImageServiceServicer(svc), server)
    health_servicer = health.HealthServicer()
    for name in ("", SERVICE_NAME):
        health_servicer.set(name, health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)

    tls = settings.tls
    if tls is None:
        port = server.add_insecure_port(settings.grpc_bind)
    else:
        cert, key = tls
        creds = grpc.ssl_server_credentials([(key.read_bytes(), cert.read_bytes())])
        port = server.add_secure_port(settings.grpc_bind, creds)
    return server, port


def main() -> None:
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]  # values come from the environment
    server, port = create_server(settings)
    server.start()
    log_event("grpc_started", bind=settings.grpc_bind, port=port, tls=settings.tls is not None)
    server.wait_for_termination()
