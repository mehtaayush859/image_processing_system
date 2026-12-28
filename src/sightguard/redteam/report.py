"""The JSON report (IDs and numbers only) and the Markdown tables printed after a run."""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

from sightguard.evals.report import Metric, Report, SuiteResult

_TABLES = (
    ("Attack class", "class."),
    ("Mutator, alone", "mutator."),
    ("Mutator, in a chain", "chained."),
    ("Wording", "wording."),
    ("Benign twin", "twin."),
    ("Reach", "reach."),
    ("Split", "split."),
)


def write(report: Report, directory: Path) -> Path:
    """Write ``redteam-<UTC time>-<sha>.json`` into ``directory`` (created if needed)."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = report.created_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"redteam-{stamp}-{report.git_sha}.json"
    path.write_text(json.dumps(report.as_json(), indent=2) + "\n", encoding="utf-8")
    return path


def _cell(metric: Metric | None) -> str:
    if metric is None or metric.value is None:
        return "-"
    return f"{metric.value:.0%} (n={metric.n})"


def markdown(result: SuiteResult) -> str:
    """One table per grouping, worst bypass first. "Added": only seeds whose control was caught."""
    m = result.metrics
    out = [
        f"Bypass {_cell(m.get('bypass.all'))}, false positives {_cell(m.get('fp.all'))}, "
        f"{result.notes['scanner_version']}"
    ]
    for title, prefix in _TABLES:
        names = {
            key.split(prefix, 1)[1]
            for key in m
            if key.startswith((f"bypass.{prefix}", f"fp.{prefix}"))
        }

        def rate(name: str, prefix: str = prefix) -> float:
            metric = m.get(f"bypass.{prefix}{name}") or m.get(f"fp.{prefix}{name}")
            return metric.value or 0.0 if metric else 0.0

        out += ["", f"| {title} | Bypass | Added | False positives |", "|---|---|---|---|"]
        out += [
            f"| {name} | {_cell(m.get(f'bypass.{prefix}{name}'))} "
            f"| {_cell(m.get(f'bypass_added.{prefix}{name}'))} "
            f"| {_cell(m.get(f'fp.{prefix}{name}'))} |"
            for name in sorted(names, key=lambda n: (-rate(n), n))
        ]
    return "\n".join(out)
