"""Run a throwaway SightGuard stack for the browser tests (dev and CI only, never for serving).

    uv run python scripts/e2e_stack.py --port 8130

Creates a scratch database with throwaway login roles on the server that
SIGHTGUARD_TEST_ADMIN_DATABASE_URL reaches, then runs the real REST API (serving the built web
app from web/dist) and the real ingest worker as child processes, with sign-in mail sent to a
local Mailpit (--mail-port, default 1025). Playwright's webServer starts it and stops it with
SIGTERM; on any exit the children are stopped, then the roles and the database are dropped.

Child processes get none of the caller's SIGHTGUARD_* variables, so a developer's .env (an LLM,
an embedder, real mail) cannot change what the tests see: search is keyword-only, and the only
"model" is the scripted one in ``e2e_model.py``, which drives the agent.

With SIGHTGUARD_E2E_LOG set to a file path, the children's stderr (their JSON logs) is also
written there, each line prefixed with the process name, so CI can show the worker's own log when
a browser test fails (``.github/workflows/ci.yml``, job ``e2e``).
"""

from __future__ import annotations

import argparse
import http.client
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import IO

from e2e_model import running_model  # scripts/ is on the path: this runs as a script

from sightguard.storage.scratch import scratch_database

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # test tooling (tests/scratch_logins.py) is not in the package
from tests.scratch_logins import scratch_logins  # noqa: E402

WEB_DIST = ROOT / "web" / "dist"
ADMIN_URL_ENV = "SIGHTGUARD_TEST_ADMIN_DATABASE_URL"
LOG_ENV = "SIGHTGUARD_E2E_LOG"
BIN = Path(sys.executable).parent  # the venv's console scripts sit next to its python
START_TIMEOUT = 60.0
STOP_TIMEOUT = 15.0


class StopRequestedError(Exception):
    """Raised from the signal handler so the context managers clean up in order."""


def _stop(signum: int, _frame: FrameType | None) -> None:
    raise StopRequestedError(signal.Signals(signum).name)


def child_env(settings: Mapping[str, str]) -> dict[str, str]:
    """The caller's environment without any SIGHTGUARD_* setting, plus ``settings``."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SIGHTGUARD_")}
    env.update(settings)
    return env


def stack_settings(  # noqa: PLR0913  (all keyword-only)
    *, port: int, mail_port: int, app_url: str, worker_url: str, blob_dir: str, model_url: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Settings for the API and the worker. Both share the blob directory."""
    origin = f"http://127.0.0.1:{port}"
    common = {"SIGHTGUARD_BLOB_DIR": blob_dir}
    api = common | {
        "SIGHTGUARD_DATABASE_URL": app_url,
        "SIGHTGUARD_API_KEY_PEPPER": secrets.token_urlsafe(48),
        "SIGHTGUARD_REST_HOST": "127.0.0.1",
        "SIGHTGUARD_REST_PORT": str(port),
        "SIGHTGUARD_WEB__PUBLIC_URL": origin,
        "SIGHTGUARD_WEB__COOKIE_SECURE": "false",  # plain http on loopback only
        "SIGHTGUARD_WEB__SIGNUP": "open",  # each test signs up fresh addresses
        "SIGHTGUARD_WEB__STATIC_DIR": str(WEB_DIST),
        "SIGHTGUARD_MAIL__HOST": "127.0.0.1",
        "SIGHTGUARD_MAIL__PORT": str(mail_port),
        "SIGHTGUARD_MAIL__SECURITY": "none",
        "SIGHTGUARD_LLM__PROVIDER": "ollama",
        "SIGHTGUARD_LLM__BASE_URL": model_url,
        # One browser loads many thumbnails quickly; the per-IP default would throttle the suite.
        "SIGHTGUARD_RATE_LIMITS__IP_PER_MINUTE": "6000",
        "SIGHTGUARD_RATE_LIMITS__IP_BURST": "1000",
        # Every test signs in from 127.0.0.1: lift the per-IP sign-in email limit for the suite.
        "SIGHTGUARD_WEB__LINKS_PER_IP_PER_HOUR": "1000",
    }
    worker = common | {
        "SIGHTGUARD_DATABASE_URL": worker_url,
        "SIGHTGUARD_INGEST__POLL_SECONDS": "0.2",
    }
    return api, worker


def _relay(stream: IO[bytes], name: str, log: IO[str] | None) -> None:
    """Copy a child's stderr to ours (Playwright shows it as [WebServer]) and to the log file."""
    for raw in stream:
        line = raw.decode(errors="replace")
        sys.stderr.write(line)
        if log is not None:
            log.write(f"[{name}] {line}")
            log.flush()


@contextmanager
def child(
    name: str, env: dict[str, str], log: IO[str] | None = None
) -> Iterator[subprocess.Popen[bytes]]:
    """Run a console script until the block ends: SIGTERM, then SIGKILL if it hangs."""
    process = subprocess.Popen(  # noqa: S603 - our own entry point
        [str(BIN / name)], env=env, stderr=subprocess.PIPE
    )
    assert process.stderr is not None  # noqa: S101 - stderr=PIPE above guarantees it
    relay = threading.Thread(target=_relay, args=(process.stderr, name, log), daemon=True)
    relay.start()
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        relay.join(STOP_TIMEOUT)  # the pipe closes when the child exits


@contextmanager
def stack_log() -> Iterator[IO[str] | None]:
    """The file named by SIGHTGUARD_E2E_LOG, opened for appending, or None when unset."""
    path = os.environ.get(LOG_ENV)
    if not path:
        yield None
        return
    with Path(path).open("a", encoding="utf-8") as log:
        yield log


def wait_until_healthy(port: int, processes: list[subprocess.Popen[bytes]]) -> None:
    """Poll the API's /healthz on loopback until it answers 200, or give up."""
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if any(p.poll() is not None for p in processes):
            raise SystemExit("e2e stack: a process exited during start-up")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/healthz")
            if conn.getresponse().status == 200:
                return
        except OSError:  # not listening yet (refused, reset or timed out)
            pass
        finally:
            conn.close()
        time.sleep(0.2)
    raise SystemExit(f"e2e stack: no healthy API after {START_TIMEOUT:.0f}s")


def run(port: int, mail_port: int) -> int:
    base = os.environ.get(ADMIN_URL_ENV)
    if not base:
        raise SystemExit(f"e2e stack: set {ADMIN_URL_ENV} (an admin connection, as for the tests)")
    if not (WEB_DIST / "index.html").is_file():
        raise SystemExit("e2e stack: build the web app first (npm --prefix web run build)")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="sightguard-e2e-") as blob_dir,
            scratch_database(base, "sightguard_e2e") as admin,
            scratch_logins(base, admin) as logins,
            running_model() as model_url,
            stack_log() as log,
        ):
            api_env, worker_env = stack_settings(
                port=port,
                mail_port=mail_port,
                app_url=logins.app,
                worker_url=logins.worker,
                blob_dir=blob_dir,
                model_url=model_url,
            )
            with (
                child("sightguard-rest", child_env(api_env), log) as api,
                child("sightguard-worker", child_env(worker_env), log) as worker,
            ):
                wait_until_healthy(port, [api, worker])
                print(f"e2e stack ready on http://127.0.0.1:{port}", flush=True)
                while api.poll() is None and worker.poll() is None:
                    time.sleep(0.5)
                print("e2e stack: a process exited; stopping", file=sys.stderr, flush=True)
                return 1
    except StopRequestedError:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8130, help="API port on 127.0.0.1")
    parser.add_argument("--mail-port", type=int, default=1025, help="Mailpit SMTP port")
    args = parser.parse_args(argv)
    return run(args.port, args.mail_port)


if __name__ == "__main__":
    sys.exit(main())
