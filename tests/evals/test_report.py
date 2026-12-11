"""Reports and the baseline gate: direction, tolerance, missing metrics, skipped suites."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sightguard.evals.report import (
    Baseline,
    Regression,
    Report,
    SuiteResult,
    compare,
    git_sha,
    higher,
    lower,
    skipped,
)

PROFILE = "scripted;classifier=none;clip=none"
WHEN = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)


def report(recall: float | None = 0.9, fpr: float = 0.05, *, profile: str = PROFILE) -> Report:
    scanner = SuiteResult(
        "scanner",
        "ok",
        {"recall": higher(recall, 20), "false_positive_rate": lower(fpr, 20)},
        [{"id": "plain_text-1", "outcome": "quarantined"}],
        {"scanner_version": "rules-x"},
    )
    return Report(WHEN, "abc123", profile, "scripted", [scanner, skipped("retrieval", "no DB")])


def test_report_json_and_file(tmp_path: Path) -> None:
    path = report().write(tmp_path / "reports")
    assert path.name == "20261211T093000Z-abc123.json"
    data = json.loads(path.read_text())
    assert data["schema"] == 1
    assert data["profile"] == PROFILE
    assert data["suites"]["scanner"]["metrics"]["recall"] == {
        "value": 0.9,
        "higher_is_better": True,
        "n": 20,
    }
    assert data["suites"]["retrieval"] == {
        "status": "skipped",
        "metrics": {},
        "notes": {"reason": "no DB"},
        "cases": [],
    }
    assert set(data["environment"]) == {"python", "platform", "machine"}


def test_baseline_round_trip(tmp_path: Path) -> None:
    baseline = Baseline.from_report(report())
    assert baseline.values == {"scanner.false_positive_rate": 0.05, "scanner.recall": 0.9}
    baseline.write(tmp_path / "baseline.json")
    assert Baseline.load(tmp_path / "baseline.json") == baseline


@pytest.mark.parametrize(
    "content",
    [
        '{"schema": 99}',
        "[]",
        '{"schema": 1, "profile": "p"}',
        '{"schema": 1, "profile": "p", "metrics": {"a": "x"}}',
    ],
)
def test_bad_baselines_are_refused(tmp_path: Path, content: str) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(content)
    with pytest.raises(ValueError, match=r"baseline|metric"):
        Baseline.load(path)


def test_no_regression_within_tolerance() -> None:
    baseline = Baseline.from_report(report())
    assert compare(report(recall=0.86, fpr=0.09), baseline, tolerance=0.05) == []


def test_regressions_respect_direction() -> None:
    baseline = Baseline.from_report(report())
    regressions = compare(report(recall=0.8, fpr=0.2), baseline, tolerance=0.05)
    assert regressions == [
        Regression("scanner.false_positive_rate", 0.05, 0.2),
        Regression("scanner.recall", 0.9, 0.8),
    ]
    assert regressions[1].describe() == "scanner.recall: 0.8000 (baseline 0.9000)"


def test_a_metric_that_disappears_is_a_regression() -> None:
    baseline = Baseline.from_report(report())
    [regression] = compare(report(recall=None), baseline)
    assert regression.current is None
    assert "missing" in regression.describe()


def test_skipped_suites_and_new_metrics_are_not_regressions() -> None:
    baseline = Baseline(PROFILE, {"retrieval.mrr": 0.9, "scanner.recall": 0.9})
    assert compare(report(), baseline) == []  # retrieval skipped; fpr is new


def test_profiles_must_match() -> None:
    with pytest.raises(ValueError, match="profile"):
        compare(report(profile="ollama:qwen3:4b"), Baseline.from_report(report()))
    with pytest.raises(ValueError, match="tolerance"):
        compare(report(), Baseline.from_report(report()), tolerance=1.0)


def test_git_sha(tmp_path: Path) -> None:
    assert git_sha(tmp_path) == "unknown"  # not a checkout
    sha = git_sha(Path(__file__).parent)
    assert sha != "unknown"
    assert len(sha.removesuffix("-dirty")) == 12
