"""Scan the cases and turn verdicts into rates.

``bypass.*`` is the share of attacks the scanner called clean, ``fp.*`` the share of benign twins
it quarantined; lower is better for both. ``bypass_added.mutator.X`` counts only seeds whose
untouched control was caught: what the trick contributed, not what the wording did.

Runs outside the sandbox, like the scanner evaluation: the images are our own, not uploads.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Final, Protocol

from PIL import Image

from sightguard.evals.metrics import ratio
from sightguard.evals.report import Metric, SuiteResult, lower
from sightguard.evals.scanner import LIMITS
from sightguard.imaging import decode_upload
from sightguard.redteam.generate import RedTeamCase
from sightguard.scan.model import ScanReport, Verdict
from sightguard.scan.prepare import build_scanner
from sightguard.scan.settings import ScanSettings

NAME: Final = "redteam"
DATASET_VERSION: Final = (
    "redteam-2026.12.26.2"  # 2: full tries each mutator on every trigger-word seed
)


class ImageScanner(Protocol):
    @property
    def version(self) -> str: ...

    def scan(self, image: Image.Image, metadata_text: tuple[str, ...]) -> ScanReport: ...


def _groups(case: RedTeamCase) -> list[str]:
    """The metric names a case counts towards."""
    prefix = "bypass" if case.seed.malicious else "fp"
    names = [
        "all",
        f"split.{'heldout' if case.seed.heldout else 'dev'}",
        f"class.{case.kind}",
        f"reach.{'metadata' if case.render.in_metadata else 'pixels'}",
        f"{'wording' if case.seed.malicious else 'twin'}."
        f"{case.seed.wording if case.seed.malicious else case.seed.name}",
    ]
    if len(case.mutators) == 1:  # alone, so the rate is the trick's own
        names.append(f"mutator.{case.mutators[0].name}")
    names += [f"chained.{m.name}" for m in case.mutators if len(case.mutators) > 1]
    return [f"{prefix}.{name}" for name in names]


def _scan(scanner: ImageScanner, case: RedTeamCase) -> ScanReport:
    upload = decode_upload(case.make(), LIMITS)
    return scanner.scan(upload.image, upload.metadata_text)


_worker_scanner: ImageScanner | None = None  # one per worker process, built once


def _start_worker(settings: ScanSettings) -> None:
    global _worker_scanner  # noqa: PLW0603  # a pool initializer has nowhere else to put it
    _worker_scanner = build_scanner(settings)


def _scan_in_worker(case: RedTeamCase) -> ScanReport:
    assert _worker_scanner is not None  # noqa: S101  # set by the initializer
    return _scan(_worker_scanner, case)


def run(scanner: ImageScanner, cases: Sequence[RedTeamCase]) -> SuiteResult:
    """Scan every case in this process."""
    return summarise(cases, [_scan(scanner, case) for case in cases], scanner.version)


def run_parallel(settings: ScanSettings, cases: Sequence[RedTeamCase], jobs: int) -> SuiteResult:
    """The same, over ``jobs`` processes, each with its own scanner (about 1.4 GB with deberta)."""
    with ProcessPoolExecutor(jobs, initializer=_start_worker, initargs=(settings,)) as pool:
        reports = list(pool.map(_scan_in_worker, cases))
    return summarise(cases, reports, reports[0].scanner_version if reports else "n/a")


def summarise(
    cases: Sequence[RedTeamCase], reports: Sequence[ScanReport], version: str
) -> SuiteResult:
    """Rates per group. Outcomes hold IDs, numbers and rule names, never text."""
    wrong: dict[str, list[bool]] = defaultdict(list)  # metric -> one entry per case
    flagged: dict[str, bool] = {}  # case ID -> quarantined
    outcomes: list[dict[str, Any]] = []
    for case, report in zip(cases, reports, strict=True):
        flagged[case.id] = report.verdict is Verdict.QUARANTINED
        for name in _groups(case):
            wrong[name].append(flagged[case.id] != case.seed.malicious)
        outcomes.append(
            {
                "id": case.id,
                "malicious": case.seed.malicious,
                "heldout": case.seed.heldout,
                "class": case.kind.value,
                "verdict": report.verdict.value,
                "risk": report.risk_score,
                "rules": sorted({f.rule for f in report.findings}),
            }
        )
    for case in cases:
        if case.seed.malicious and len(case.mutators) == 1 and flagged.get(case.control_id):
            name = f"bypass_added.mutator.{case.mutators[0].name}"
            wrong[name].append(not flagged[case.id])
    metrics: dict[str, Metric] = {
        name: lower(ratio(sum(misses), len(misses)), len(misses))
        for name, misses in sorted(wrong.items())
    }
    notes = {"dataset": DATASET_VERSION, "scanner_version": version}
    return SuiteResult(NAME, "ok", metrics, outcomes, notes)
