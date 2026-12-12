"""Stage timings measured inside the sandbox child, replayed as spans by the parent.

The child is a fresh process under rlimits with no exporter, network or file writes, so it cannot
emit spans itself. Instead it records ``(name, start, end)`` with the wall clock, which parent and
child share, and returns them with its result; ``tracing.replay_stages`` turns them into spans with
those exact times. This module has no OpenTelemetry import, so the child stays light.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Stage:
    name: str  # from a fixed vocabulary (e.g. "scan.ocr.224:nearest"), never input-derived
    start_ns: int  # time.time_ns(): comparable across processes on one host
    end_ns: int


class StageClock:
    """Collects the stages of one sandbox job, in the order they finish."""

    def __init__(self) -> None:
        self._stages: list[Stage] = []

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Time the block; it is recorded even if it raises (the span shows where time went)."""
        start = time.time_ns()
        try:
            yield
        finally:
            self._stages.append(Stage(name, start, time.time_ns()))

    @property
    def stages(self) -> tuple[Stage, ...]:
        return tuple(self._stages)
