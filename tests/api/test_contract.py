"""One behaviour, two transports: every case runs over both REST and gRPC."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sightguard.errors import ErrorCode
from sightguard.evals.images import encode
from tests.api.conftest import TEST_LIMITS, Keys, RestTransport, Transport
from tests.images import decode, disallowed_formats, marker_png, png_header_only, white_corner

ALL_OPS: list[dict[str, Any]] = [
    {"op": "flip", "axis": "horizontal"},
    {"op": "rotate", "degrees_cw": 90},
    {"op": "grayscale"},
    {"op": "resize", "width": 10, "height": 20},
]


def test_full_chain_with_thumbnail(transport: Transport, keys: Keys) -> None:
    out = transport.transform(
        marker_png(), ALL_OPS, {"max_width": 5, "max_height": 5}, keys.transform
    )
    assert out.code is None
    assert (out.width, out.height) == (10, 20)
    assert decode(out.image).mode == "L"
    assert decode(out.thumbnail).size == (2, 5)  # 10x20 fitted into 5x5


def test_transports_return_identical_bytes(
    rest_client: TestClient, transport: Transport, keys: Keys
) -> None:
    reference = RestTransport(rest_client).transform(marker_png(), ALL_OPS, None, keys.transform)
    assert transport.transform(marker_png(), ALL_OPS, None, keys.transform).image == reference.image


def test_thumbnail_defaults_to_256(transport: Transport, keys: Keys) -> None:
    out = transport.transform(marker_png((600, 300)), [], {}, keys.transform)
    assert decode(out.thumbnail).size == (256, 128)


def test_rotate_right_is_clockwise(transport: Transport, keys: Keys) -> None:
    """B1."""
    out = transport.transform(
        marker_png(), [{"op": "rotate", "degrees_cw": 90}], key=keys.transform
    )
    assert white_corner(decode(out.image)) == (19, 0)


def test_rotates_keep_their_own_angles(transport: Transport, keys: Keys) -> None:
    """B2."""
    ops = [{"op": "rotate", "degrees_cw": 90}, {"op": "rotate", "degrees_cw": -90}]
    out = transport.transform(marker_png(), ops, key=keys.transform)
    assert white_corner(decode(out.image)) == (0, 0)


# --- AB8: authentication and authorization matrix -------------------------------------------


@pytest.mark.parametrize(
    ("key_name", "expected"),
    [
        ("missing", ErrorCode.UNAUTHENTICATED),
        ("garbage", ErrorCode.UNAUTHENTICATED),
        ("forged", ErrorCode.UNAUTHENTICATED),
        ("no_scope", ErrorCode.PERMISSION_DENIED),
        ("transform", None),
    ],
)
def test_authz_matrix(
    transport: Transport, keys: Keys, key_name: str, expected: ErrorCode | None
) -> None:
    key = {
        "missing": None,
        "garbage": "not-a-key",
        "forged": keys.transform[:-6] + "AAAAAA",
        "no_scope": keys.no_scope,
        "transform": keys.transform,
    }[key_name]
    assert transport.transform(marker_png(), [], key=key).code is expected


def test_auth_is_checked_before_parsing(transport: Transport) -> None:
    """An unauthenticated caller learns nothing about the payload, and costs no decode."""
    assert transport.transform(b"GIF89a", [], key=None).code is ErrorCode.UNAUTHENTICATED


# --- Attacks AB1-AB4 and invalid requests ---------------------------------------------------


def test_transform_bomb_is_cheap_to_reject(transport: Transport, keys: Keys) -> None:
    """AB1 / audit S1."""
    tiny = encode(Image.new("RGB", (1, 1)))
    started = time.monotonic()
    out = transport.transform(
        tiny, [{"op": "resize", "width": 30000, "height": 30000}], key=keys.transform
    )
    assert out.code is ErrorCode.LIMIT_EXCEEDED
    assert time.monotonic() - started < 1.0


def test_decompression_bomb(transport: Transport, keys: Keys) -> None:
    """AB2."""
    out = transport.transform(png_header_only(50_000, 50_000), key=keys.transform)
    assert out.code is ErrorCode.PAYLOAD_TOO_LARGE


@pytest.mark.parametrize("fmt", sorted(disallowed_formats()))
def test_disallowed_format(transport: Transport, keys: Keys, fmt: str) -> None:
    """AB3 / audit S6."""
    out = transport.transform(disallowed_formats()[fmt], key=keys.transform)
    assert out.code is ErrorCode.UNSUPPORTED_FORMAT


def test_polyglot_payload_not_echoed(transport: Transport, keys: Keys) -> None:
    """AB4."""
    payload = b"<?php system($_GET['c']); ?>"
    out = transport.transform(marker_png() + payload, key=keys.transform)
    assert out.code is None
    assert payload not in out.image


def test_upload_over_byte_limit(transport: Transport, keys: Keys) -> None:
    data = marker_png() + b"\x00" * TEST_LIMITS.max_bytes
    assert transport.transform(data, key=keys.transform).code is ErrorCode.PAYLOAD_TOO_LARGE


@pytest.mark.parametrize(
    "ops",
    [
        [{"op": "sharpen"}],  # B5: unknown op is an error, not a silent no-op
        [{"op": "rotate", "degrees_cw": 720}],
        [{"op": "resize", "width": 0, "height": 10}],
        [{"op": "flip", "axis": "unspecified"}],
    ],
)
def test_invalid_ops(transport: Transport, keys: Keys, ops: list[dict[str, object]]) -> None:
    assert (
        transport.transform(marker_png(), ops, key=keys.transform).code is ErrorCode.INVALID_REQUEST
    )


def test_too_many_ops(transport: Transport, keys: Keys) -> None:
    ops = [{"op": "grayscale"}] * (TEST_LIMITS.max_ops + 1)
    assert (
        transport.transform(marker_png(), ops, key=keys.transform).code is ErrorCode.LIMIT_EXCEEDED
    )


def test_errors_do_not_leak_internals(transport: Transport, keys: Keys) -> None:
    """Audit S8: corrupt input yields a stable code, not a library exception string."""
    out = transport.transform(b"\x89PNG\r\n\x1a\n" + b"junk" * 10, key=keys.transform)
    assert out.code is ErrorCode.CORRUPT_IMAGE
