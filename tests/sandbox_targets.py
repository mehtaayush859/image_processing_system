"""Misbehaving stand-ins for the transform function, run inside the sandbox child process."""

from __future__ import annotations

import os
import tempfile
import time

from sightguard.imaging import Limits, TransformResult, TransformSpec


def sleep_forever(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    time.sleep(3600)
    raise AssertionError("unreachable")


def burn_cpu(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    while True:
        pass


def crash(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    os._exit(3)


def allocate_too_much(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    blob = bytearray(2 * 1024**3)
    raise AssertionError(len(blob))


def write_file(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    """Reports whether writing to disk was blocked by RLIMIT_FSIZE=0."""
    try:
        with tempfile.TemporaryFile() as f:
            f.write(b"x" * 4096)
            f.flush()
    except OSError:
        return TransformResult(image=b"blocked", thumbnail=None, width=0, height=0)
    return TransformResult(image=b"written", thumbnail=None, width=0, height=0)
