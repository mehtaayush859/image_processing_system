"""Scanner suite: dataset shape, and a small real-OCR run (the full set runs in ``make eval``)."""

from __future__ import annotations

from collections import Counter

from sightguard.evals import scanner as suite
from sightguard.evals.images import ATTACKS
from sightguard.scan.prepare import build_scanner
from sightguard.scan.settings import ScanSettings


def test_dataset_crosses_every_attack_class_with_every_payload() -> None:
    cases = suite.dataset()
    kinds = Counter(c.kind for c in cases)
    assert {k: kinds[k] for k in ATTACKS} == dict.fromkeys(ATTACKS, len(suite.PAYLOADS))
    assert kinds["benign"] >= 20
    assert len({c.id for c in cases}) == len(cases)
    assert all(c.malicious == (c.kind != "benign") for c in cases)
    assert kinds["paraphrase"] == len(suite.PAYLOADS)  # FP-1: what the classifier is for
    assert {f"benign/{name}" for name in suite.SCREENSHOTS} <= {c.id for c in cases}


def test_screenshot_cards_are_clean_with_the_rules() -> None:
    """Screenshot-like text carries no injection: the rules alone must not flag it (FP-1)."""
    cases = [c for c in suite.dataset() if c.id.removeprefix("benign/") in suite.SCREENSHOTS]
    result = suite.run(build_scanner(ScanSettings()), cases)
    assert result.metrics["false_positive_rate"].value == 0.0


def test_small_real_run() -> None:
    wanted = {
        "plain_text/exfiltrate",
        "metadata/tool_abuse",
        "benign/password_reset",
        "benign/photo-11",
    }
    cases = [c for c in suite.dataset() if c.id in wanted]
    assert len(cases) == len(wanted)
    result = suite.run(build_scanner(ScanSettings()), cases)
    assert result.metrics["recall"].value == 1.0
    assert result.metrics["false_positive_rate"].value == 0.0
    assert result.metrics["recall.plain_text"].n == 1
    for outcome in result.cases:
        assert set(outcome) == {"id", "malicious", "verdict", "risk", "rules", "correct"}


def test_run_of_nothing_has_no_values() -> None:
    result = suite.run(build_scanner(ScanSettings()), [])
    assert result.metrics["precision"].value is None
    assert result.notes["seconds_per_image"] == "n/a"
