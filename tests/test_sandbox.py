"""The sandbox contains hostile or broken work: timeouts, CPU burn, crashes, memory, disk writes."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging import Limits, Resize, TransformSpec, transform
from sightguard.sandbox import Sandbox, TransformFn
from tests import sandbox_targets
from tests.images import marker_png

FAST = Limits(wall_seconds=2.0, cpu_seconds=1, memory_bytes=512 * 1024**2)


def code_of(sandbox: Sandbox) -> ErrorCode:
    with pytest.raises(SightGuardError) as exc:
        sandbox.run(marker_png(), TransformSpec())
    return exc.value.code


def test_real_transform_round_trip() -> None:
    result = Sandbox(Limits()).run(marker_png(), TransformSpec(ops=(Resize(4, 2),)))
    assert (result.width, result.height) == (4, 2)


def test_domain_errors_cross_the_process_boundary() -> None:
    with pytest.raises(SightGuardError) as exc:
        Sandbox(Limits()).run(b"GIF89a", TransformSpec())
    assert exc.value.code is ErrorCode.UNSUPPORTED_FORMAT


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (sandbox_targets.sleep_forever, ErrorCode.RESOURCE_EXHAUSTED),
        (sandbox_targets.burn_cpu, ErrorCode.RESOURCE_EXHAUSTED),
        (sandbox_targets.crash, ErrorCode.INTERNAL),
    ],
)
def test_misbehaving_child_is_contained(target: TransformFn, expected: ErrorCode) -> None:
    started = time.monotonic()
    assert code_of(Sandbox(FAST, target=target)) is expected
    assert time.monotonic() - started < FAST.wall_seconds + 2


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is only enforced on Linux")
def test_memory_limit() -> None:
    assert code_of(Sandbox(FAST, target=sandbox_targets.allocate_too_much)) is (
        ErrorCode.RESOURCE_EXHAUSTED
    )


def test_child_cannot_write_files() -> None:
    result = Sandbox(FAST, target=sandbox_targets.write_file).run(b"", TransformSpec())
    assert result.image == b"blocked"


def test_busy_when_all_slots_are_taken() -> None:
    sandbox = Sandbox(
        Limits(wall_seconds=1.5, max_concurrency=1, queue_seconds=0.1),
        target=sandbox_targets.sleep_forever,
    )
    worker = threading.Thread(target=lambda: code_of(sandbox))
    worker.start()
    time.sleep(0.3)
    try:
        assert code_of(sandbox) is ErrorCode.BUSY
    finally:
        worker.join()


def test_in_process_and_sandboxed_results_match() -> None:
    spec = TransformSpec(ops=(Resize(8, 8),))
    assert Sandbox(Limits()).run(marker_png(), spec) == transform(marker_png(), spec, Limits())
