"""REST-specific behaviour: route coverage, body cap, filenames, logs."""

from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from sightguard.api.rest.app import PUBLIC_PATHS, create_app
from sightguard.config import Settings
from sightguard.logs import JsonFormatter
from tests.api.conftest import TEST_LIMITS, Keys, operations
from tests.images import marker_png


def test_every_route_requires_auth_unless_allowlisted(settings: Settings) -> None:
    """AB8: deny by default. A new route without auth fails this test."""
    app = create_app(settings)
    client = TestClient(app)
    ops = operations(app)
    assert ("POST", "/v1/transform") in ops
    for method, path in ops:
        resp = client.request(method, path)
        if path in PUBLIC_PATHS:
            assert resp.status_code != 401, path
        else:
            assert resp.status_code == 401, (method, path)


def test_healthz_is_public(rest_client: TestClient) -> None:
    assert rest_client.get("/healthz").json() == {"status": "ok"}


def test_healthz_answers_head(rest_client: TestClient) -> None:
    """Uptime monitors probe with HEAD; a 405 would page as an outage."""
    assert rest_client.head("/healthz").status_code == 200


def test_body_cap_rejects_before_reading(rest_client: TestClient, keys: Keys) -> None:
    """SR-03: a declared oversize body is refused from Content-Length alone."""
    resp = rest_client.post(
        "/v1/transform",
        content=b"x" * (TEST_LIMITS.max_bytes * 2),
        headers={
            "Authorization": f"Bearer {keys.transform}",
            "Content-Type": "multipart/form-data",
        },
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"


def test_chunked_body_cap(rest_client: TestClient, keys: Keys) -> None:
    """Without Content-Length the stream is counted and cut off."""

    def chunks() -> object:
        for _ in range(64):
            yield b"x" * 16_384

    resp = rest_client.post(
        "/v1/transform",
        content=chunks(),  # type: ignore[arg-type]
        headers={
            "Authorization": f"Bearer {keys.transform}",
            "Content-Type": "multipart/form-data; boundary=sg",
        },
    )
    assert resp.status_code == 413


def test_spec_rejects_unknown_fields(rest_client: TestClient, keys: Keys) -> None:
    """SR-01."""
    resp = rest_client.post(
        "/v1/transform",
        files={"image": ("a.png", marker_png(), "image/png")},
        data={"spec": json.dumps({"ops": [], "callback_url": "http://169.254.169.254/"})},
        headers={"Authorization": f"Bearer {keys.transform}"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


def test_spec_must_be_json(rest_client: TestClient, keys: Keys) -> None:
    resp = rest_client.post(
        "/v1/transform",
        files={"image": ("a.png", marker_png(), "image/png")},
        data={"spec": "{not json"},
        headers={"Authorization": f"Bearer {keys.transform}"},
    )
    assert resp.status_code == 400


@settings(
    max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    filename=st.text(min_size=1, max_size=80) | st.sampled_from(["../../etc/passwd", "..\\x.png"])
)
def test_filenames_are_ignored(rest_client: TestClient, keys: Keys, filename: str) -> None:
    """AB6: the client filename is never used for storage or echoed back."""
    resp = rest_client.post(
        "/v1/transform",
        files={"image": (filename, marker_png(), "image/png")},
        data={"spec": "{}"},
        headers={"Authorization": f"Bearer {keys.transform}"},
    )
    assert resp.status_code == 200
    assert set(resp.json()) == {"image", "thumbnail", "width", "height"}


@pytest.fixture
def json_log() -> object:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("sightguard")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)


def test_hostile_header_cannot_forge_log_lines(
    rest_client: TestClient, json_log: io.StringIO
) -> None:
    """AB15 / audit S9: every record stays one valid JSON line with no raw control characters."""
    hostile = 'sg_\n{"event":"admin_login"}\x1b[2J_x'
    rest_client.post("/v1/transform", headers={"Authorization": f"Bearer {hostile}"})
    lines = json_log.getvalue().splitlines()
    assert lines
    for line in lines:
        record = json.loads(line)
        assert "\x1b" not in line
        assert "admin_login" not in line
        assert record["event"]


def test_api_docs_are_off_by_default(rest_client: TestClient) -> None:
    """R4: no public schema or Swagger page (CDN scripts, no CSP) unless asked for."""
    for path in ("/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc"):
        assert rest_client.get(path).status_code == 404, path


def test_api_docs_can_be_turned_on(settings: Settings) -> None:
    with TestClient(create_app(settings.model_copy(update={"api_docs": True}))) as client:
        assert client.get("/openapi.json").json()["info"]["title"] == "SightGuard"
        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "content-security-policy" not in docs.headers  # Swagger loads CDN assets


def test_without_docs_every_path_gets_the_strict_csp(rest_client: TestClient) -> None:
    for path in ("/docs", "/openapi.json", "/healthz"):
        assert "default-src" in rest_client.get(path).headers["content-security-policy"], path


def test_the_schema_is_exported_even_with_docs_off(settings: Settings) -> None:
    """scripts/export_openapi.py (make openapi) builds the schema without serving it."""
    assert "/v1/transform" in create_app(settings).openapi()["paths"]
