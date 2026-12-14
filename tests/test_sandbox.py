"""The sandbox contains hostile or broken work: timeouts, CPU burn, crashes, memory, disk writes."""

from __future__ import annotations

import os
import sys
import threading
import time

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from prometheus_client import REGISTRY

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


# Skipped only on a developer's Mac: CI (Linux) always runs it, and fails it on any other OS.
@pytest.mark.skipif(
    sys.platform != "linux" and os.environ.get("CI") != "true",
    reason="RLIMIT_AS is only enforced on Linux",
)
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


def runs(outcome: str) -> float:
    return REGISTRY.get_sample_value("sightguard_sandbox_runs_total", {"outcome": outcome}) or 0.0


def test_runs_are_traced_and_counted_by_outcome(spans: InMemorySpanExporter) -> None:
    ok, killed = runs("ok"), runs("resource_exhausted")
    Sandbox(Limits()).run(marker_png(), TransformSpec())
    assert code_of(Sandbox(FAST, target=sandbox_targets.sleep_forever)) is (
        ErrorCode.RESOURCE_EXHAUSTED
    )
    assert (runs("ok"), runs("resource_exhausted")) == (ok + 1, killed + 1)
    first, second = [s for s in spans.get_finished_spans() if s.name == "sandbox.run"]
    assert first.attributes is not None
    assert first.attributes["sightguard.input_bytes"] == len(marker_png())
    assert first.status.status_code is not StatusCode.ERROR
    assert second.status.status_code is StatusCode.ERROR
    assert second.attributes is not None
    assert second.attributes["sightguard.error_code"] == "resource_exhausted"
    assert "time limit" not in second.to_json()  # the code, never the message
