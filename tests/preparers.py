"""Fast, deterministic stand-ins for ``sightguard.scan.prepare.prepare`` (no OCR).

Module level so they pickle into the sandbox child. Worker and API tests use them; the real
scanner is exercised in ``tests/scan``.
"""

from __future__ import annotations

from sightguard.imaging import Limits, normalize
from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.prepare import Prepared

VERSION = "rules-test;ocr=fake;classifier=none"
SUSPICIOUS = Finding("override_instructions", Source.OCR, ("native",), 0.9, "ignore previous")


def clean(data: bytes, limits: Limits) -> Prepared:
    return Prepared(normalize(data, limits), ScanReport(0.0, Verdict.CLEAN, (), VERSION))


def suspicious(data: bytes, limits: Limits) -> Prepared:
    report = ScanReport(0.9, Verdict.QUARANTINED, (SUSPICIOUS,), VERSION)
    return Prepared(normalize(data, limits), report)
