"""Rescanning a quarantined image (M14): what a new scan of the stored PNG cannot see.

Only the normalised PNG is kept; the upload, and with it the EXIF/XMP/PNG text the first scan
read, is gone. So the pixels are scanned again, and the old report's metadata findings are carried
over as they were: their risk (noisy-OR of their scores, at least the score any one metadata value
got) still counts, and the image is released only if both together stay under the threshold.
"""

from __future__ import annotations

from collections.abc import Sequence

from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.rules import combine


def carry_metadata(report: ScanReport, previous: Sequence[Finding], threshold: float) -> ScanReport:
    """``report`` (a scan of the stored PNG) plus the metadata findings of ``previous``."""
    carried = [f for f in previous if f.source is Source.METADATA and f not in report.findings]
    if not carried:
        return report
    risk = max(report.risk_score, round(combine(f.score for f in carried), 4))
    findings = tuple(sorted((*report.findings, *carried), key=lambda f: f.score, reverse=True))
    verdict = Verdict.QUARANTINED if risk >= threshold else Verdict.CLEAN
    return ScanReport(risk, verdict, findings, report.scanner_version, report.ocr_text)
