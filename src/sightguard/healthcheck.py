"""``sightguard-healthcheck``: the container's HEALTHCHECK probe (R6).

One image runs several roles (REST, gRPC, worker), so the probe finds its role from the
container's main process (PID 1, or the command after ``--init``'s tini), or takes it as an
argument, and checks it on loopback:

- ``rest``: ``GET /healthz`` answers 200 ``{"status": "ok"}``;
- ``grpc``: the standard gRPC health service answers SERVING (with TLS: a TLS handshake);
- ``worker`` and anything else: no port to probe. Docker restarts a process that exits.

With TLS, the probe trusts exactly the server's own certificate file (``SIGHTGUARD_TLS_CERT_FILE``)
and not its host name, which is the public one, not ``127.0.0.1``. Only environment variables are
read: the probe never needs the app's secrets.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc

TIMEOUT_SECONDS: Final = 3.0
ROLES: Final = {"sightguard-rest": "rest", "sightguard-grpc": "grpc", "sightguard-worker": "worker"}
DEFAULT_REST_PORT: Final = 8000
DEFAULT_GRPC_PORT: Final = 50052
LOOPBACK: Final = "127.0.0.1"


def role_from_cmdline(cmdline: bytes) -> str | None:
    """The role of a process from its ``/proc/<pid>/cmdline`` (NUL-separated arguments)."""
    for arg in cmdline.split(b"\0"):
        role = ROLES.get(Path(arg.decode(errors="replace")).name)
        if role is not None:
            return role
    return None


@dataclass(frozen=True, slots=True)
class Probe:
    role: str  # "rest" or "grpc"
    port: int
    cert_file: Path | None  # the server's own certificate: TLS on

    def run(self) -> bool:
        """True if the server answers healthy within the timeout."""
        try:
            return self._rest() if self.role == "rest" else self._grpc()
        except OSError, ssl.SSLError, http.client.HTTPException, grpc.RpcError, ValueError:
            return False

    @staticmethod
    def _tls_context(cert_file: Path) -> ssl.SSLContext:
        context = ssl.create_default_context(cafile=cert_file)
        # Pin the server's own leaf certificate: accept it as a trust anchor (no chain needed),
        # and skip the name check, since it names the public host, not 127.0.0.1.
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        context.check_hostname = False
        return context

    def _rest(self) -> bool:
        conn: http.client.HTTPConnection
        if self.cert_file is None:
            conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=TIMEOUT_SECONDS)
        else:
            context = self._tls_context(self.cert_file)
            # An explicit context that verifies the pinned certificate (Python 3.14).
            conn = http.client.HTTPSConnection(  # nosemgrep: httpsconnection-detected
                LOOPBACK, self.port, timeout=TIMEOUT_SECONDS, context=context
            )
        try:
            conn.request("GET", "/healthz")
            response = conn.getresponse()
            body = response.read(1024)
        finally:
            conn.close()
        return response.status == 200 and json.loads(body) == {"status": "ok"}

    def _grpc(self) -> bool:
        if self.cert_file is not None:
            # gRPC cannot skip the host-name check, so prove a TLS server with this certificate
            # is listening instead.
            with (
                socket.create_connection((LOOPBACK, self.port), timeout=TIMEOUT_SECONDS) as raw,
                self._tls_context(self.cert_file).wrap_socket(raw),
            ):
                return True
        with grpc.insecure_channel(f"{LOOPBACK}:{self.port}") as channel:
            reply = health_pb2_grpc.HealthStub(channel).Check(
                health_pb2.HealthCheckRequest(service=""), timeout=TIMEOUT_SECONDS
            )
        return bool(reply.status == health_pb2.HealthCheckResponse.SERVING)


def probe_for(role: str | None, env: Mapping[str, str]) -> Probe | None:
    """The probe for a role, configured as the server is (same variables), or None."""
    cert = env.get("SIGHTGUARD_TLS_CERT_FILE")
    cert_file = Path(cert) if cert else None
    if role == "rest":
        return Probe("rest", int(env.get("SIGHTGUARD_REST_PORT", DEFAULT_REST_PORT)), cert_file)
    if role == "grpc":
        bind = env.get("SIGHTGUARD_GRPC_BIND", f"0.0.0.0:{DEFAULT_GRPC_PORT}")
        return Probe("grpc", int(bind.rsplit(":", 1)[1]), cert_file)
    return None


def _own_role() -> str | None:
    try:
        return role_from_cmdline(Path("/proc/1/cmdline").read_bytes())
    except OSError:  # not Linux, or no /proc: nothing to detect
        return None


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) > 1 or (args and args[0] not in {"rest", "grpc", "worker"}):
        print("usage: sightguard-healthcheck [rest|grpc|worker]", file=sys.stderr)
        return 2
    role = args[0] if args else _own_role()
    probe = probe_for(role, os.environ)
    if probe is None:
        print(f"healthy: no probe for {role or 'this process'}")
        return 0
    if probe.run():
        print(f"healthy: {probe.role} on port {probe.port}")
        return 0
    print(f"unhealthy: {probe.role} on port {probe.port}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
