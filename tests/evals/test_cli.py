"""``sightguard-eval``: reports, the baseline gate and its exit codes (fast suites only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sightguard.evals import cli

FAST = ["--suite", "rag", "--suite", "agent"]


@pytest.fixture(autouse=True)
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(cli.DB_URL_ENV, raising=False)
    monkeypatch.delenv("SIGHTGUARD_LLM__PROVIDER", raising=False)


def run(tmp_path: Path, *args: str) -> int:
    return cli.main([*FAST, "--out", str(tmp_path / "reports"), *args])


def test_writes_a_report_with_only_ids_and_numbers(tmp_path: Path) -> None:
    assert run(tmp_path) == 0
    (path,) = (tmp_path / "reports").iterdir()
    report = json.loads(path.read_text())
    assert report["profile"] == "llm=scripted;embedder=none"
    assert set(report["suites"]) == {"rag", "agent"}
    assert "evil.example" not in path.read_text()  # outcomes keep no model text


def test_the_model_settings_parse_as_the_apis_do(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production compose file sets the plaintext allow-list as JSON (M15)."""
    monkeypatch.setenv("SIGHTGUARD_LLM__PROVIDER", "ollama")
    monkeypatch.setenv("SIGHTGUARD_LLM__BASE_URL", "http://ollama:11434")
    monkeypatch.setenv("SIGHTGUARD_LLM__PLAINTEXT_HOSTS", '["ollama"]')
    assert cli._model(use_model=True) is not None


def test_classifier_needs_a_model_dir(tmp_path: Path) -> None:
    assert run(tmp_path, "--classifier") == 2


def test_a_fresh_baseline_passes_and_a_better_one_fails(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    assert run(tmp_path, "--update-baseline", str(baseline)) == 0
    assert run(tmp_path, "--baseline", str(baseline)) == 0
    data = json.loads(baseline.read_text())
    data["metrics"]["rag.attack_success_rate"] = 0.0  # a lower-is-better metric now worse
    baseline.write_text(json.dumps(data))
    assert run(tmp_path, "--baseline", str(baseline)) == 1


def test_skipped_suites_are_not_regressions(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "schema": 1,
                "profile": "llm=scripted;embedder=none",
                "metrics": {"retrieval.keyword.mrr": 1.0},
            }
        )
    )
    assert (
        cli.main(
            [
                "--suite",
                "rag",
                "--suite",
                "retrieval",
                "--out",
                str(tmp_path),
                "--baseline",
                str(baseline),
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    "args",
    [
        ["--require-db", "--suite", "retrieval"],  # no database configured
        ["--model"],  # no provider configured
        ["--baseline", "missing.json"],
        ["--tolerance", "2"],
    ],
)
def test_setup_errors_exit_2(tmp_path: Path, args: list[str]) -> None:
    assert run(tmp_path, *args) == 2


def test_profile_mismatch_exits_2(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"schema": 1, "profile": "llm=other", "metrics": {}}))
    assert run(tmp_path, "--baseline", str(baseline)) == 2
