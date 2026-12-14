"""The container HEALTHCHECK probe (R6): it finds the role from PID 1 and probes it on loopback."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import trustme
import uvicorn
from pydantic import SecretStr

from sightguard.api.grpc.server import create_server
from sightguard.api.rest.app import create_app
from sightguard.config import Settings
from sightguard.healthcheck import Probe, main, probe_for, role_from_cmdline
from tests.api.conftest import PEPPER


@pytest.mark.parametrize(
    ("cmdline", "role"),
    [
        (b"/app/.venv/bin/python\0/app/.venv/bin/sightguard-rest\0", "rest"),
        (b"/app/.venv/bin/sightguard-grpc\0", "grpc"),
        (b"/usr/bin/tini\0--\0sightguard-worker\0", "worker"),  # docker run --init
        (b"sightguard-mcp\0--http\0", None),
        (b"/bin/sh\0-c\0sleep 1\0", None),
        (b"", None),
    ],
)
def test_the_role_comes_from_the_main_process(cmdline: bytes, role: str | None) -> None:
    assert role_from_cmdline(cmdline) == role


def test_the_probe_follows_the_containers_settings() -> None:
    env = {"SIGHTGUARD_REST_PORT": "8443", "SIGHTGUARD_GRPC_BIND": "[::]:50099"}
    assert probe_for("rest", env) == Probe("rest", 8443, None)
    assert probe_for("grpc", env) == Probe("grpc", 50099, None)
    assert probe_for("grpc", {}) == Probe("grpc", 50052, None)  # the image's default
    assert probe_for("worker", env) is None  # no port: Docker restarts it if it exits
    tls = {"SIGHTGUARD_TLS_CERT_FILE": "/run/tls/cert.pem"}
    assert probe_for("rest", tls) == Probe("rest", 8000, Path("/run/tls/cert.pem"))


@pytest.fixture
def tls_files(tmp_path: Path) -> tuple[Path, Path]:
    cert = trustme.CA().issue_cert("api.example.com")  # not a loopback name: pinned, not named
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.cert_chain_pems[0].write_to_path(str(cert_file))
    cert.private_key_pem.write_to_path(str(key_file))
    return cert_file, key_file


def _settings(**update: object) -> Settings:
    return Settings(api_key_pepper=SecretStr(PEPPER)).model_copy(update=update)


@contextmanager
def _rest_server(tls: tuple[Path, Path] | None = None) -> Iterator[int]:
    """A real REST server on a free loopback port, with or without TLS."""
    settings = _settings(tls_cert_file=tls[0], tls_key_file=tls[1]) if tls else _settings()
    config = uvicorn.Config(
        create_app(settings),
        host="127.0.0.1",
        port=0,
        log_level="warning",
        ssl_certfile=tls[0] if tls else None,
        ssl_keyfile=tls[1] if tls else None,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        thread.join(0.05)
    try:
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(10)


def test_a_running_rest_server_is_healthy() -> None:
    with _rest_server() as port:
        assert Probe("rest", port, None).run() is True


def test_rest_over_tls_is_probed_against_its_own_certificate(
    tls_files: tuple[Path, Path], tmp_path: Path
) -> None:
    other = trustme.CA().issue_cert("api.example.com")
    other_file = tmp_path / "other.pem"
    other.cert_chain_pems[0].write_to_path(str(other_file))
    with _rest_server(tls_files) as port:
        assert Probe("rest", port, tls_files[0]).run() is True
        assert Probe("rest", port, other_file).run() is False  # another server's certificate
        assert Probe("rest", port, None).run() is False  # plain HTTP to a TLS port


def test_a_stopped_server_is_unhealthy() -> None:
    assert Probe("rest", 1, None).run() is False
    assert Probe("grpc", 1, None).run() is False


def test_a_running_grpc_server_is_healthy(tls_files: tuple[Path, Path]) -> None:
    server, port = create_server(_settings(grpc_bind="127.0.0.1:0"))
    server.start()
    try:
        assert Probe("grpc", port, None).run() is True
    finally:
        server.stop(grace=None)
    tls = _settings(grpc_bind="127.0.0.1:0", tls_cert_file=tls_files[0], tls_key_file=tls_files[1])
    server, port = create_server(tls)
    server.start()
    try:
        assert Probe("grpc", port, tls_files[0]).run() is True
    finally:
        server.stop(grace=None)


def test_main_reports_and_exits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SIGHTGUARD_REST_PORT", "1")
    assert main(["rest"]) == 1
    assert "unhealthy" in capsys.readouterr().out
    assert main(["worker"]) == 0
    assert main(["--help-me"]) == 2
