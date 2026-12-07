"""Run the same contract cases over REST and gRPC through one small adapter interface."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

import grpc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sightguard.api.grpc.server import create_server
from sightguard.api.rest.app import create_app
from sightguard.auth import Scope, generate_key
from sightguard.cli import rpc_error_code
from sightguard.config import Settings
from sightguard.errors import ErrorCode
from sightguard.imaging import Limits
from sightguard.ratelimit import RateLimits
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc

PEPPER = "test-pepper-" + "x" * 32
TEST_LIMITS = Limits(max_bytes=200_000, wall_seconds=10.0)
# The contract suite sends many requests from one client; rate limiting has its own tests.
NO_RATE_LIMITS = RateLimits(
    ip_per_minute=100_000, ip_burst=100_000, key_per_minute=100_000, key_burst=100_000
)


@dataclass(frozen=True)
class Keys:
    transform: str
    no_scope: str


@dataclass(frozen=True)
class Outcome:
    code: ErrorCode | None
    image: bytes = b""
    thumbnail: bytes = b""
    width: int = 0
    height: int = 0


class Transport(Protocol):
    name: str

    def transform(
        self,
        image: bytes,
        ops: list[dict[str, Any]] | None = None,
        thumbnail: dict[str, int] | None = None,
        key: str | None = None,
    ) -> Outcome: ...


@pytest.fixture(scope="session")
def keys_and_settings() -> tuple[Keys, Settings]:
    transform_key, transform_rec = generate_key(PEPPER, {Scope.TRANSFORM})
    none_key, none_rec = generate_key(PEPPER, set())
    settings = Settings(
        api_key_pepper=SecretStr(PEPPER),
        api_keys=[transform_rec, none_rec],
        grpc_bind="127.0.0.1:0",
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
    )
    return Keys(transform_key, none_key), settings


@pytest.fixture(scope="session")
def keys(keys_and_settings: tuple[Keys, Settings]) -> Keys:
    return keys_and_settings[0]


@pytest.fixture(scope="session")
def settings(keys_and_settings: tuple[Keys, Settings]) -> Settings:
    return keys_and_settings[1]


class RestTransport:
    name = "rest"

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def transform(
        self,
        image: bytes,
        ops: list[dict[str, Any]] | None = None,
        thumbnail: dict[str, int] | None = None,
        key: str | None = None,
    ) -> Outcome:
        spec: dict[str, Any] = {"ops": ops or []}
        if thumbnail is not None:
            spec["thumbnail"] = thumbnail
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        resp = self.client.post(
            "/v1/transform",
            files={"image": ("upload.png", image, "application/octet-stream")},
            data={"spec": json.dumps(spec)},
            headers=headers,
        )
        body = resp.json()
        if resp.status_code != 200:
            return Outcome(ErrorCode(body["error"]["code"]))
        return Outcome(
            None,
            base64.b64decode(body["image"]),
            base64.b64decode(body["thumbnail"] or ""),
            body["width"],
            body["height"],
        )


def to_proto_op(op: dict[str, Any]) -> pb.Op:
    match op:
        case {"op": "flip", "axis": axis}:
            return pb.Op(flip=pb.Flip(axis=pb.Flip.Axis.Value(f"AXIS_{str(axis).upper()}")))
        case {"op": "rotate", "degrees_cw": deg}:
            return pb.Op(rotate=pb.Rotate(degrees_cw=deg))
        case {"op": "grayscale"}:
            return pb.Op(grayscale=pb.Grayscale())
        case {"op": "resize", "width": w, "height": h}:
            return pb.Op(resize=pb.Resize(width=w, height=h))
        case _:
            return pb.Op()  # unknown op: no oneof field set


class GrpcTransport:
    name = "grpc"

    def __init__(self, stub: pb_grpc.ImageServiceStub) -> None:
        self.stub = stub

    def transform(
        self,
        image: bytes,
        ops: list[dict[str, Any]] | None = None,
        thumbnail: dict[str, int] | None = None,
        key: str | None = None,
    ) -> Outcome:
        request = pb.TransformRequest(image=image, ops=[to_proto_op(o) for o in ops or []])
        if thumbnail is not None:
            request.thumbnail.CopyFrom(pb.Thumbnail(**thumbnail))
        metadata = (("authorization", f"Bearer {key}"),) if key else None
        try:
            resp = self.stub.Transform(request, metadata=metadata, timeout=30)
        except grpc.RpcError as err:
            return Outcome(ErrorCode(rpc_error_code(err)))
        return Outcome(None, resp.image, resp.thumbnail, resp.width, resp.height)


@pytest.fixture(scope="session")
def rest_client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture(scope="session")
def grpc_target(settings: Settings) -> Iterator[str]:
    server, port = create_server(settings)
    server.start()
    yield f"127.0.0.1:{port}"
    server.stop(grace=None)


@pytest.fixture(scope="session")
def grpc_channel(grpc_target: str) -> Iterator[grpc.Channel]:
    with grpc.insecure_channel(grpc_target) as channel:
        yield channel


@pytest.fixture(params=["rest", "grpc"])
def transport(
    request: pytest.FixtureRequest, rest_client: TestClient, grpc_channel: grpc.Channel
) -> Transport:
    if request.param == "rest":
        return RestTransport(rest_client)
    return GrpcTransport(pb_grpc.ImageServiceStub(grpc_channel))


def operations(app: FastAPI) -> list[tuple[str, str]]:
    """Every (METHOD, path) the app serves, from its OpenAPI schema.

    FastAPI >= 0.165 wraps included routers lazily, so ``app.routes`` no longer lists the
    /v1 routes; the generated schema is the public, complete view.
    """
    paths: dict[str, dict[str, object]] = app.openapi()["paths"]
    return [(method.upper(), path) for path, item in paths.items() for method in item]
