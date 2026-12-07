"""SR-12 over both transports: per-IP limits apply before authentication, per-key after."""

from __future__ import annotations

from collections.abc import Iterator

import grpc
import pytest
from fastapi.testclient import TestClient

from sightguard.api.grpc.server import (
    RETRY_AFTER_KEY,
    create_server,
    current_principal,
    peer_host,
)
from sightguard.api.rest.app import create_app
from sightguard.cli import rpc_error_code
from sightguard.config import Settings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ratelimit import RateLimits
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc
from tests.api.conftest import Keys
from tests.images import marker_png

TIGHT_IP = RateLimits(ip_per_minute=1, ip_burst=2, key_per_minute=1000, key_burst=1000)
TIGHT_KEY = RateLimits(ip_per_minute=1000, ip_burst=1000, key_per_minute=1, key_burst=1)


def with_limits(settings: Settings, limits: RateLimits) -> Settings:
    return settings.model_copy(update={"rate_limits": limits})


def rest_transform(client: TestClient, key: str | None) -> tuple[int, dict[str, str], str]:
    resp = client.post(
        "/v1/transform",
        files={"image": ("a.png", marker_png(), "image/png")},
        headers={"Authorization": f"Bearer {key}"} if key else {},
    )
    return resp.status_code, dict(resp.headers), resp.json().get("error", {}).get("code", "")


def test_rest_ip_limit_applies_before_auth(settings: Settings) -> None:
    with TestClient(create_app(with_limits(settings, TIGHT_IP))) as client:
        assert rest_transform(client, None)[0] == 401
        assert rest_transform(client, None)[0] == 401
        status, headers, code = rest_transform(client, None)
    assert (status, code) == (429, "rate_limited")
    assert headers["retry-after"] == "60"


def test_rest_key_limit(settings: Settings, keys: Keys) -> None:
    with TestClient(create_app(with_limits(settings, TIGHT_KEY))) as client:
        assert rest_transform(client, keys.transform)[0] == 200
        assert rest_transform(client, keys.transform)[0] == 429
        # Another key is not affected by the first key's bucket (it fails auth on scope).
        assert rest_transform(client, keys.no_scope)[0] == 403


@pytest.fixture
def tight_grpc(settings: Settings) -> Iterator[pb_grpc.ImageServiceStub]:
    server, port = create_server(with_limits(settings, TIGHT_KEY))
    server.start()
    with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
        yield pb_grpc.ImageServiceStub(channel)
    server.stop(grace=None)


def test_grpc_key_limit_with_retry_after(tight_grpc: pb_grpc.ImageServiceStub, keys: Keys) -> None:
    request = pb.TransformRequest(image=marker_png())
    metadata = (("authorization", f"Bearer {keys.transform}"),)
    tight_grpc.Transform(request, metadata=metadata, timeout=30)
    with pytest.raises(grpc.RpcError) as exc:
        tight_grpc.Transform(request, metadata=metadata, timeout=30)
    err = exc.value
    assert isinstance(err, grpc.Call)
    assert err.code() is grpc.StatusCode.RESOURCE_EXHAUSTED
    assert rpc_error_code(err) == ErrorCode.RATE_LIMITED
    assert dict(err.trailing_metadata() or ())[RETRY_AFTER_KEY] == "60"


def test_grpc_ip_limit_applies_before_auth(settings: Settings) -> None:
    server, port = create_server(with_limits(settings, TIGHT_IP))
    server.start()
    try:
        with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = pb_grpc.ImageServiceStub(channel)
            codes = []
            for _ in range(3):
                with pytest.raises(grpc.RpcError) as exc:
                    stub.Transform(pb.TransformRequest(image=b"x"), timeout=10)
                codes.append(rpc_error_code(exc.value))
    finally:
        server.stop(grace=None)
    assert codes == ["unauthenticated", "unauthenticated", "rate_limited"]


@pytest.mark.parametrize(
    ("peer", "host"),
    [
        ("ipv4:127.0.0.1:50123", "127.0.0.1"),
        ("ipv6:[::1]:50123", "::1"),
        ("ipv6:%5B::1%5D:50123", "::1"),
        ("unix:/tmp/sock", "unix:/tmp/sock"),
    ],
)
def test_peer_host(peer: str, host: str) -> None:
    assert peer_host(peer) == host


def test_servicer_refuses_without_interceptor() -> None:
    """Defence in depth: the servicer never runs without a principal from the interceptor."""
    with pytest.raises(SightGuardError) as exc:
        current_principal()
    assert exc.value.code is ErrorCode.UNAUTHENTICATED


def test_grpc_message_is_parsed_only_after_auth(grpc_channel: grpc.Channel, keys: Keys) -> None:
    """Raw bytes reach the interceptor: unauthenticated garbage is refused as unauthenticated,
    and authenticated garbage as invalid_request (never an internal error)."""
    call: grpc.UnaryUnaryMultiCallable[bytes, bytes] = grpc_channel.unary_unary(
        "/sightguard.v1.ImageService/Transform"
    )
    garbage = b"\xff\xff\xff\xff"
    with pytest.raises(grpc.RpcError) as exc:
        call(garbage, timeout=10)
    assert rpc_error_code(exc.value) == "unauthenticated"
    with pytest.raises(grpc.RpcError) as exc:
        call(garbage, metadata=(("authorization", f"Bearer {keys.transform}"),), timeout=10)
    assert rpc_error_code(exc.value) == "invalid_request"
