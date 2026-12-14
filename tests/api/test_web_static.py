"""Serving the built web app: real files, the index.html fallback, and nothing outside the root."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from sightguard.api.rest.web import APP_CSP, SecurityHeadersMiddleware, mount_web_app
from sightguard.errors import SightGuardError

INDEX = "<!doctype html><title>SightGuard</title>"


@pytest.fixture
def site(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "assets" / "app-1a2b.js").write_text("console.log(1)")
    (root / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    (root / "link.txt").symlink_to(tmp_path / "secret.txt")
    return root


@pytest.fixture
def client(site: Path) -> TestClient:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware, hsts=True, docs=False)

    @app.exception_handler(SightGuardError)
    async def _error(_: object, exc: SightGuardError) -> JSONResponse:
        return JSONResponse({"error": {"code": exc.code.value}}, status_code=404)

    @app.get("/v1/real")
    def real() -> dict[str, bool]:
        return {"ok": True}

    mount_web_app(app, site)
    return TestClient(app)


def test_files_are_served_with_the_right_caching(client: TestClient) -> None:
    js = client.get("/assets/app-1a2b.js")
    assert js.text == "console.log(1)"
    assert js.headers["cache-control"] == "public, max-age=31536000, immutable"
    icon = client.get("/favicon.svg")
    assert icon.headers["cache-control"] == "no-cache"
    assert icon.headers["content-security-policy"] == APP_CSP
    assert icon.headers["strict-transport-security"].startswith("max-age=")


@pytest.mark.parametrize("path", ["/", "/keys", "/assets/01JF0000000000000000000000", "/a/b/c"])
def test_client_routes_get_the_app_shell(client: TestClient, path: str) -> None:
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.text == INDEX
    assert resp.headers["cache-control"] == "no-cache"  # a new deploy is picked up at once


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.txt",
        "/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/link.txt",  # a symlink out of the root
    ],
)
def test_nothing_outside_the_root_is_served(client: TestClient, path: str) -> None:
    resp = client.get(path)
    assert "TOP SECRET" not in resp.text
    assert resp.text == INDEX


def test_api_paths_never_fall_through_to_the_app(client: TestClient) -> None:
    assert client.get("/v1/real").json() == {"ok": True}  # registered routes still win
    for path in ("/v1", "/v1/", "/v1/nope", "/v1/assets/x/y"):
        resp = client.get(path)
        assert resp.status_code == 404, path
        assert resp.json() == {"error": {"code": "not_found"}}


def test_a_missing_build_is_refused_at_start_up(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"index\.html"):
        mount_web_app(FastAPI(), tmp_path)
