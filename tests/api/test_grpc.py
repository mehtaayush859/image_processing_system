"""gRPC-specific behaviour: health, message limits, TLS, safe binding."""

from __future__ import annotations

from pathlib import Path

import grpc
import pytest
import trustme
from grpc_health.v1 import health_pb2, health_pb2_grpc
from pydantic import SecretStr

from sightguard.api.grpc.server import METHOD_SCOPES, create_server
from sightguard.cli import rpc_error_code
from sightguard.config import Settings
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc
from tests.api.conftest import PEPPER, TEST_LIMITS, Keys
from tests.images import marker_png

PUBLIC_BIND = "0.0.0.0:0"


def test_health_is_public(grpc_channel: grpc.Channel) -> None:
    stub = health_pb2_grpc.HealthStub(grpc_channel)
    resp = stub.Check(health_pb2.HealthCheckRequest(service=""), timeout=5)
    assert resp.status == health_pb2.HealthCheckResponse.SERVING


def test_oversize_message_rejected_by_transport(grpc_channel: grpc.Channel, keys: Keys) -> None:
    stub = pb_grpc.ImageServiceStub(grpc_channel)
    with pytest.raises(grpc.RpcError) as exc:
        stub.Transform(
            pb.TransformRequest(image=b"x" * (TEST_LIMITS.max_bytes * 2)),
            metadata=(("authorization", f"Bearer {keys.transform}"),),
            timeout=10,
        )
    assert rpc_error_code(exc.value) == "resource_exhausted"


def test_unknown_method_is_denied(grpc_channel: grpc.Channel) -> None:
    call: grpc.UnaryUnaryMultiCallable[bytes, bytes] = grpc_channel.unary_unary(
        "/sightguard.v1.ImageService/DeleteEverything"
    )
    with pytest.raises(grpc.RpcError) as exc:
        call(b"", timeout=5)
    assert rpc_error_code(exc.value) == "permission_denied"


def test_every_rpc_has_a_scope() -> None:
    """Deny by default: a new RPC without an entry in METHOD_SCOPES fails this test."""
    service = pb.DESCRIPTOR.services_by_name["ImageService"]
    methods = {f"/{service.full_name}/{m.name}" for m in service.methods}
    assert methods == set(METHOD_SCOPES)


def test_refuses_plaintext_on_public_interface() -> None:
    """SR-14 / audit S4-S5: binding beyond loopback requires TLS (or an explicit opt-out)."""
    with pytest.raises(ValueError, match="TLS"):
        Settings(api_key_pepper=SecretStr(PEPPER), grpc_bind=PUBLIC_BIND)


@pytest.fixture
def tls_files(tmp_path: Path) -> tuple[Path, Path, bytes]:
    ca = trustme.CA()
    cert = ca.issue_cert("localhost", "127.0.0.1")
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.cert_chain_pems[0].write_to_path(str(cert_file))
    cert.private_key_pem.write_to_path(str(key_file))
    return cert_file, key_file, ca.cert_pem.bytes()


def test_tls_server(tls_files: tuple[Path, Path, bytes], keys: Keys, settings: Settings) -> None:
    cert_file, key_file, ca_pem = tls_files
    tls_settings = settings.model_copy(
        update={"grpc_bind": PUBLIC_BIND, "tls_cert_file": cert_file, "tls_key_file": key_file}
    )
    server, port = create_server(tls_settings)
    server.start()
    try:
        creds = grpc.ssl_channel_credentials(root_certificates=ca_pem)
        with grpc.secure_channel(f"localhost:{port}", creds) as channel:
            resp = pb_grpc.ImageServiceStub(channel).Transform(
                pb.TransformRequest(image=marker_png()),
                metadata=(("authorization", f"Bearer {keys.transform}"),),
                timeout=30,
            )
        assert resp.width == 40
    finally:
        server.stop(grace=None)
