"""Request IDs, server spans, access logs and request metrics on both transports (M9)."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from typing import cast

import grpc
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from prometheus_client import REGISTRY

from sightguard.api.grpc.server import SERVICE_NAME
from sightguard.ids import is_ulid
from sightguard.logs import JsonFormatter
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc
from tests.api.conftest import Keys
from tests.images import marker_png
from tests.spans import named

TRANSFORM = f"/{SERVICE_NAME}/Transform"
CALLER_TRACE = "0af7651916cd43dd8448eb211c80319c"
CALLER = f"00-{CALLER_TRACE}-b7ad6b7169203331-01"


@pytest.fixture
def json_log() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("sightguard")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)


def _records(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def _requests(transport: str, route: str, code: str) -> float:
    value = REGISTRY.get_sample_value(
        "sightguard_requests_total", {"transport": transport, "route": route, "code": code}
    )
    return value or 0.0


def _transform(client: TestClient, key: str | None, headers: dict[str, str] | None = None) -> str:
    """POST a tiny transform; returns the request ID header."""
    resp = client.post(
        "/v1/transform",
        files={"image": ("a.png", marker_png(), "application/octet-stream")},
        data={"spec": json.dumps({"ops": [{"op": "grayscale"}]})},
        headers={**({"Authorization": f"Bearer {key}"} if key else {}), **(headers or {})},
    )
    request_id = resp.headers["x-request-id"]
    assert is_ulid(request_id)
    return request_id


# --- REST ------------------------------------------------------------------------------------


def test_only_our_server_span_is_recorded(
    rest_client: TestClient, keys: Keys, spans: InMemorySpanExporter
) -> None:
    """FastAPI's native telemetry (raw paths, query strings, exception logs) stays off."""
    rest_client.get("/v1/assets?cursor=secret-cursor", headers={"Authorization": "Bearer x"})
    _transform(rest_client, keys.transform)
    finished = spans.get_finished_spans()
    assert [s.name for s in finished if s.kind is SpanKind.SERVER] == [
        "GET unmatched",
        "POST /v1/transform",
    ]
    assert not any(s.name.startswith("fastapi.") for s in finished)
    assert "secret-cursor" not in "".join(s.to_json() for s in finished)


def test_rest_request_id_ties_header_logs_and_span(
    rest_client: TestClient, keys: Keys, spans: InMemorySpanExporter, json_log: io.StringIO
) -> None:
    request_id = _transform(rest_client, keys.transform)
    server = named(spans.get_finished_spans(), "POST /v1/transform")
    assert server.kind is SpanKind.SERVER
    assert server.attributes is not None
    assert server.attributes["http.route"] == "/v1/transform"
    assert server.attributes["http.response.status_code"] == 200
    assert server.attributes["sightguard.request_id"] == request_id
    records = _records(json_log)
    assert {r["event"] for r in records} >= {"transform", "http_request"}
    trace_id = format(server.context.trace_id, "032x")
    for record in records:  # every line of this request, from the service up to the access log
        assert record["request_id"] == request_id
        assert record["trace_id"] == trace_id


def test_rest_every_response_has_a_fresh_request_id(rest_client: TestClient) -> None:
    ids = {
        _transform(rest_client, None),  # 401
        rest_client.get("/healthz").headers["x-request-id"],
        rest_client.get("/no/such/path").headers["x-request-id"],  # 404
    }
    assert len(ids) == 3
    assert all(is_ulid(i) for i in ids)


def test_rest_client_cannot_choose_the_request_id(rest_client: TestClient) -> None:
    resp = rest_client.get("/healthz", headers={"X-Request-ID": "forged"})
    assert resp.headers.get_list("x-request-id") != ["forged"]
    assert is_ulid(resp.headers["x-request-id"])


def test_rest_metrics_use_route_templates_and_bound_labels(
    rest_client: TestClient, keys: Keys
) -> None:
    before_ok = _requests("rest", "/v1/transform", "200")
    before_denied = _requests("rest", "/v1/transform", "401")
    before_unmatched = _requests("rest", "unmatched", "404")
    _transform(rest_client, keys.transform)
    _transform(rest_client, "sg_bad_key")
    rest_client.get("/v1/assets/01JF0000000000000000000000")  # not mounted in stateless mode
    assert _requests("rest", "/v1/transform", "200") == before_ok + 1
    assert _requests("rest", "/v1/transform", "401") == before_denied + 1
    assert _requests("rest", "unmatched", "404") == before_unmatched + 1
    denied = REGISTRY.get_sample_value(
        "sightguard_auth_denied_total", {"transport": "rest", "code": "unauthenticated"}
    )
    assert denied is not None
    assert denied >= 1


def test_rest_untrusted_traceparent_is_only_linked(
    rest_client: TestClient, spans: InMemorySpanExporter
) -> None:
    rest_client.get("/healthz", headers={"traceparent": CALLER})
    server = named(spans.get_finished_spans(), "GET /healthz")
    assert server.parent is None
    assert format(server.context.trace_id, "032x") != CALLER_TRACE
    assert [format(link.context.trace_id, "032x") for link in server.links] == [CALLER_TRACE]


def test_rest_body_limit_refusals_are_observed(
    rest_client: TestClient, keys: Keys, spans: InMemorySpanExporter
) -> None:
    resp = rest_client.post(
        "/v1/transform",
        content=b"x" * 10_000_000,
        headers={"Authorization": f"Bearer {keys.transform}", "Content-Type": "image/png"},
    )
    assert resp.status_code == 413
    assert is_ulid(resp.headers["x-request-id"])
    server = named(spans.get_finished_spans(), "POST unmatched")  # refused before routing
    assert server.attributes is not None
    assert server.attributes["http.response.status_code"] == 413


def test_rest_unknown_methods_share_one_label(
    rest_client: TestClient, spans: InMemorySpanExporter
) -> None:
    rest_client.request("BREW", "/healthz")
    assert named(spans.get_finished_spans(), "_OTHER /healthz")


# --- gRPC ------------------------------------------------------------------------------------


def _call(
    channel: grpc.Channel, key: str | None, extra: tuple[tuple[str, str], ...] = ()
) -> tuple[grpc.StatusCode, dict[str, str]]:
    stub = pb_grpc.ImageServiceStub(channel)
    metadata = ((("authorization", f"Bearer {key}"),) if key else ()) + extra
    request = pb.TransformRequest(image=marker_png(), ops=[pb.Op(grayscale=pb.Grayscale())])
    try:
        _, call = stub.Transform.with_call(request, metadata=metadata, timeout=30)
    except grpc.RpcError as err:
        failed = cast("grpc.Call", err)  # a failed unary call is both RpcError and Call
        return failed.code(), {k: str(v) for k, v in failed.initial_metadata()}
    return call.code(), {k: str(v) for k, v in call.initial_metadata()}


def test_grpc_request_id_span_and_log(
    grpc_channel: grpc.Channel, keys: Keys, spans: InMemorySpanExporter, json_log: io.StringIO
) -> None:
    before = _requests("grpc", TRANSFORM, "OK")
    code, metadata = _call(grpc_channel, keys.transform)
    assert code is grpc.StatusCode.OK
    request_id = metadata["x-request-id"]
    assert is_ulid(request_id)
    server = named(spans.get_finished_spans(), TRANSFORM)
    assert server.kind is SpanKind.SERVER
    assert server.attributes is not None
    assert server.attributes["sightguard.request_id"] == request_id
    assert server.status.status_code is not StatusCode.ERROR
    logged = [r for r in _records(json_log) if r.get("request_id") == request_id]
    assert {r["event"] for r in logged} >= {"grpc_authorized", "transform", "grpc_request"}
    assert _requests("grpc", TRANSFORM, "OK") == before + 1


def test_grpc_refusals_carry_a_request_id_and_an_error_status(
    grpc_channel: grpc.Channel, spans: InMemorySpanExporter
) -> None:
    before = _requests("grpc", TRANSFORM, "UNAUTHENTICATED")
    code, metadata = _call(grpc_channel, None)
    assert code is grpc.StatusCode.UNAUTHENTICATED
    assert is_ulid(metadata["x-request-id"])
    server = named(spans.get_finished_spans(), TRANSFORM)
    assert server.status.status_code is StatusCode.ERROR
    assert server.attributes is not None
    assert server.attributes["sightguard.error_code"] == "unauthenticated"
    assert _requests("grpc", TRANSFORM, "UNAUTHENTICATED") == before + 1


def test_grpc_untrusted_traceparent_is_only_linked(
    grpc_channel: grpc.Channel, keys: Keys, spans: InMemorySpanExporter
) -> None:
    _call(grpc_channel, keys.transform, (("traceparent", CALLER),))
    server = named(spans.get_finished_spans(), TRANSFORM)
    assert server.parent is None
    assert [format(link.context.trace_id, "032x") for link in server.links] == [CALLER_TRACE]


def test_grpc_unknown_methods_are_not_observed_as_new_labels(
    grpc_channel: grpc.Channel, spans: InMemorySpanExporter
) -> None:
    """Deny by default refuses them; the client-chosen name never becomes a span or label."""
    call: grpc.UnaryUnaryMultiCallable[bytes, bytes] = grpc_channel.unary_unary(
        f"/{SERVICE_NAME}/Nope{'x' * 50}"
    )
    with pytest.raises(grpc.RpcError) as exc:
        call(b"", timeout=5)
    assert isinstance(exc.value, grpc.Call)
    assert exc.value.code() is grpc.StatusCode.PERMISSION_DENIED
    server = named(spans.get_finished_spans(), "unknown")
    assert "Nope" not in str(server.to_json())
    assert _requests("grpc", "unknown", "PERMISSION_DENIED") >= 1
