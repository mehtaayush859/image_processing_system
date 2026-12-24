"""Carrying an old report's metadata findings into a rescan of the stored PNG (M14)."""

from __future__ import annotations

from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.rescan import carry_metadata

THRESHOLD = 0.5
OCR = Finding("override_instructions", Source.OCR, ("native",), 0.9, "ignore previous")
EXIF = Finding("override_instructions", Source.METADATA, (), 0.3, "ignore previous")
XMP = Finding("role_play", Source.METADATA, (), 0.4, "you are now")
CLEAN = ScanReport(0.1, Verdict.CLEAN, (), "rules-new", "invoice total")


def test_without_metadata_findings_the_new_report_stands() -> None:
    assert carry_metadata(CLEAN, (OCR,), THRESHOLD) is CLEAN  # old pixel findings are dropped


def test_metadata_findings_combine_and_can_keep_it_quarantined() -> None:
    merged = carry_metadata(CLEAN, (OCR, EXIF, XMP), THRESHOLD)
    assert merged.verdict is Verdict.QUARANTINED
    assert merged.risk_score == 0.58  # noisy-OR of 0.3 and 0.4: above either alone
    assert merged.findings == (XMP, EXIF)  # highest first
    assert (merged.scanner_version, merged.ocr_text) == ("rules-new", "invoice total")


def test_weak_metadata_findings_still_release() -> None:
    merged = carry_metadata(CLEAN, (EXIF,), THRESHOLD)
    assert (merged.verdict, merged.risk_score, merged.findings) == (Verdict.CLEAN, 0.3, (EXIF,))


def test_a_finding_the_new_scan_also_made_is_not_doubled() -> None:
    held = ScanReport(0.6, Verdict.QUARANTINED, (XMP, OCR), "rules-new")
    merged = carry_metadata(held, (XMP,), THRESHOLD)
    assert merged is held
