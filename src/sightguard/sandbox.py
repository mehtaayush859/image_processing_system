"""Run untrusted image work in a short-lived child process with OS resource limits (SR-06).

Each request gets a fresh child from a forkserver (preloaded with Pillow, so start-up is cheap).
The child sets rlimits on itself before touching any input:

* RLIMIT_CPU    - CPU seconds; the kernel kills the child with SIGXCPU.
* RLIMIT_AS     - address space (Linux only; macOS does not enforce it, so dev Macs rely on
                  the wall-clock kill and container memory limits).
* RLIMIT_FSIZE  - 0: the child cannot write files.
* RLIMIT_CORE   - 0: no core dumps containing user images.

The parent enforces a wall-clock deadline and a concurrency cap, so a flood of slow requests
queues briefly and then fails fast with BUSY instead of exhausting the host.
"""

from __future__ import annotations

import multiprocessing
import resource
import sys
import threading
import time
from collections.abc import Callable
from functools import partial
from multiprocessing.connection import Connection
from typing import Any, Literal, cast

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging import Limits, TransformResult, TransformSpec, transform
from sightguard.telemetry.metrics import SANDBOX_RUNS, SANDBOX_SECONDS
from sightguard.telemetry.tracing import span

type TransformFn = Callable[[bytes, TransformSpec, Limits], TransformResult]
type _Reply = tuple[Literal["ok"], Any] | tuple[Literal["error"], SightGuardError]

_CONTEXT = multiprocessing.get_context("forkserver")
# Children unpickle ``_child`` from this module: preloading it (and so Pillow via imaging, and the
# telemetry imports) in the forkserver keeps them out of every child's start-up.
_PRELOAD = ["sightguard.sandbox"]
_CONTEXT.set_forkserver_preload(_PRELOAD)


def preload_modules(*modules: str) -> None:
    """Also import ``modules`` once in the forkserver, so each child starts with them loaded.

    Takes effect only if called before the first sandbox child starts the forkserver.
    """
    _CONTEXT.set_forkserver_preload([*_PRELOAD, *modules])


def _set_limits(limits: Limits) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (limits.memory_bytes, limits.memory_bytes))


def _with_spec(
    target: TransformFn, spec: TransformSpec, data: bytes, limits: Limits
) -> TransformResult:
    return target(data, spec, limits)


def _child(
    conn: Connection, fn: Callable[[bytes, Limits], object], data: bytes, limits: Limits
) -> None:
    _set_limits(limits)
    reply: _Reply
    try:
        reply = ("ok", fn(data, limits))
    except SightGuardError as err:
        reply = ("error", err)
    except MemoryError:
        reply = ("error", SightGuardError(ErrorCode.RESOURCE_EXHAUSTED, "memory limit reached"))
    # Any other exception is a bug: it exits the child non-zero and the parent reports INTERNAL.
    conn.send(reply)
    conn.close()


class Sandbox:
    def __init__(self, limits: Limits, target: TransformFn = transform) -> None:
        self.limits = limits
        self.target = target
        self._slots = threading.BoundedSemaphore(limits.max_concurrency)

    def run(self, data: bytes, spec: TransformSpec) -> TransformResult:
        """Apply ``spec`` to ``data`` with the configured transform target."""
        return self.call(partial(_with_spec, self.target, spec), data)

    def call[R](self, fn: Callable[[bytes, Limits], R], data: bytes) -> R:
        """Run ``fn(data, limits)`` in a fresh limited child. ``fn`` must be picklable.

        Traced as ``sandbox.run`` and counted by outcome: ``ok`` or the error code, so limit
        kills (``resource_exhausted``) and saturation (``busy``) show on a dashboard.
        """
        started = time.perf_counter()
        outcome = ErrorCode.INTERNAL.value
        with span("sandbox.run", {"sightguard.input_bytes": len(data)}):
            try:
                result = self._call(fn, data)
            except SightGuardError as err:
                outcome = err.code.value
                raise
            else:
                outcome = "ok"
                return result
            finally:
                SANDBOX_RUNS.labels(outcome).inc()
                SANDBOX_SECONDS.observe(time.perf_counter() - started)

    def _call[R](self, fn: Callable[[bytes, Limits], R], data: bytes) -> R:
        if not self._slots.acquire(timeout=self.limits.queue_seconds):
            raise SightGuardError(ErrorCode.BUSY, "server is busy; retry later")
        try:
            reply = self._run_child(fn, data)
        finally:
            self._slots.release()
        if reply[0] == "error":
            raise reply[1]
        return cast("R", reply[1])

    def _run_child(self, fn: Callable[[bytes, Limits], object], data: bytes) -> _Reply:
        receiver, sender = _CONTEXT.Pipe(duplex=False)
        proc = _CONTEXT.Process(target=_child, args=(sender, fn, data, self.limits), daemon=True)
        proc.start()
        sender.close()
        try:
            if not receiver.poll(self.limits.wall_seconds):
                raise SightGuardError(ErrorCode.RESOURCE_EXHAUSTED, "processing time limit reached")
            reply: _Reply = receiver.recv()
        except EOFError:
            proc.join(timeout=1)
            raise self._crash_error(proc.exitcode) from None
        finally:
            receiver.close()
            if proc.is_alive():
                proc.kill()
            proc.join()
        return reply

    @staticmethod
    def _crash_error(exitcode: int | None) -> SightGuardError:
        if exitcode is not None and exitcode < 0:  # killed by a signal, e.g. SIGXCPU or OOM kill
            return SightGuardError(
                ErrorCode.RESOURCE_EXHAUSTED, "processing resource limit reached"
            )
        return SightGuardError(ErrorCode.INTERNAL, "internal error")
