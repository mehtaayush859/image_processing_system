"""Suite results, the JSON report, and the regression gate against a committed baseline.

A report records *what was measured under which conditions*: git SHA (with ``-dirty`` when the
tree had changes), mode, model, options, platform, sample sizes and per-case outcomes. Per-case
outcomes hold IDs, labels and outcome codes only, never image text or model answers, so reports
are safe to keep and diff.

The baseline is a flat map ``"suite.metric" -> value`` plus the ``profile`` it was made with.
Comparing a report with a baseline of another profile is refused: a scripted run and a real-model
run, or a run with and without the classifier, measure different things.
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

SCHEMA_VERSION: Final = 1
DEFAULT_TOLERANCE: Final = 0.05  # absolute; one case in twenty


@dataclass(frozen=True, slots=True)
class Metric:
    value: float | None  # None: nothing to measure (no cases of this kind)
    higher_is_better: bool
    n: int  # how many cases (or queries) the value is computed from

    def as_json(self) -> dict[str, Any]:
        value = None if self.value is None else round(self.value, 4)
        return {"value": value, "higher_is_better": self.higher_is_better, "n": self.n}


def higher(value: float | None, n: int) -> Metric:
    return Metric(value, True, n)


def lower(value: float | None, n: int) -> Metric:
    return Metric(value, False, n)


@dataclass(frozen=True, slots=True)
class SuiteResult:
    name: str
    status: Literal["ok", "skipped"]
    metrics: dict[str, Metric] = field(default_factory=dict)
    cases: list[dict[str, Any]] = field(default_factory=list)  # IDs and outcomes only
    notes: dict[str, str] = field(default_factory=dict)  # versions, options, why skipped

    def as_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "metrics": {k: m.as_json() for k, m in sorted(self.metrics.items())},
            "notes": dict(sorted(self.notes.items())),
            "cases": self.cases,
        }


def skipped(name: str, reason: str) -> SuiteResult:
    return SuiteResult(name, "skipped", notes={"reason": reason})


@dataclass(frozen=True, slots=True)
class Report:
    created_at: datetime
    git_sha: str
    profile: str  # mode and options, e.g. "scripted;classifier=none;clip=none"
    model: str
    suites: list[SuiteResult]

    def metrics(self) -> dict[str, Metric]:
        """Every metric of every suite that ran, keyed ``suite.metric``."""
        return {
            f"{suite.name}.{name}": metric
            for suite in self.suites
            if suite.status == "ok"
            for name, metric in suite.metrics.items()
        }

    def as_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "created_at": self.created_at.isoformat(timespec="seconds"),
            "git_sha": self.git_sha,
            "profile": self.profile,
            "model": self.model,
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(terse=True),
                "machine": platform.machine(),
            },
            "suites": {s.name: s.as_json() for s in self.suites},
        }

    def write(self, directory: Path) -> Path:
        """Write ``<UTC date>-<sha>.json`` into ``directory`` (created if needed)."""
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.created_at.astimezone(UTC):%Y%m%dT%H%M%SZ}-{self.git_sha}.json"
        path.write_text(json.dumps(self.as_json(), indent=2) + "\n", encoding="utf-8")
        return path


def git_sha(cwd: Path) -> str:
    """Short HEAD SHA, ``-dirty`` if the tree has changes; ``unknown`` outside a git checkout."""
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        # Fixed argument lists, no shell, no user input (S603 is about untrusted input).
        head = subprocess.run(  # noqa: S603
            [git, "rev-parse", "--short=12", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        status = subprocess.run(  # noqa: S603
            [git, "status", "--porcelain", "--untracked-files=no"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
    except OSError, subprocess.SubprocessError:
        return "unknown"
    return f"{head}-dirty" if status else head


@dataclass(frozen=True, slots=True)
class Baseline:
    profile: str
    values: dict[str, float]

    @classmethod
    def from_report(cls, report: Report) -> Baseline:
        values = {k: m.value for k, m in report.metrics().items() if m.value is not None}
        return cls(report.profile, {k: round(v, 4) for k, v in sorted(values.items())})

    @classmethod
    def load(cls, path: Path) -> Baseline:
        """Raises ``ValueError`` for a file that is not a baseline of this schema."""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            raise ValueError(f"{path} is not a schema-{SCHEMA_VERSION} baseline")
        profile, values = data.get("profile"), data.get("metrics")
        if not isinstance(profile, str) or not isinstance(values, dict):
            raise ValueError(f"{path} needs a profile and a metrics map")
        if not all(isinstance(v, int | float) for v in values.values()):
            raise ValueError(f"{path}: every baseline metric must be a number")
        return cls(profile, {str(k): float(v) for k, v in values.items()})

    def write(self, path: Path) -> None:
        data = {"schema": SCHEMA_VERSION, "profile": self.profile, "metrics": self.values}
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True, slots=True)
class Regression:
    metric: str
    baseline: float
    current: float | None  # None: the metric is gone or had nothing to measure

    def describe(self) -> str:
        now = "missing" if self.current is None else f"{self.current:.4f}"
        return f"{self.metric}: {now} (baseline {self.baseline:.4f})"


def compare(
    report: Report, baseline: Baseline, tolerance: float = DEFAULT_TOLERANCE
) -> list[Regression]:
    """Metrics that got worse than the baseline by more than ``tolerance``.

    Only suites that ran are compared, so a locally skipped suite is not a regression (CI runs
    every suite). A baseline metric missing from a suite that ran is a regression. New metrics
    are not: they join the baseline when it is next updated. Raises ``ValueError`` when the
    profiles differ.
    """
    if not 0 <= tolerance < 1:
        raise ValueError("tolerance must be in [0, 1)")
    if report.profile != baseline.profile:
        raise ValueError(
            f"baseline profile {baseline.profile!r} does not match this run ({report.profile!r})"
        )
    ran = {s.name for s in report.suites if s.status == "ok"}
    current: Mapping[str, Metric] = report.metrics()
    regressions = []
    for name, base in sorted(baseline.values.items()):
        if name.split(".", 1)[0] not in ran:
            continue
        metric = current.get(name)
        if metric is None or metric.value is None:
            regressions.append(Regression(name, base, None))
        else:
            worse = base - metric.value if metric.higher_is_better else metric.value - base
            if worse > tolerance:
                regressions.append(Regression(name, base, metric.value))
    return regressions
