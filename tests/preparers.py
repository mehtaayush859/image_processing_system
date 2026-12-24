"""Fast, deterministic stand-ins for ``sightguard.scan.prepare.prepare`` (no OCR, no CLIP).

Module level so they pickle into the sandbox child. Worker and API tests use them; the real
scanner is exercised in ``tests/scan`` and real CLIP in ``tests/search``. ``clean`` plays OCR by
reading the image's PNG text chunks (see ``tests.images.text_png``) and embeds with the fake
colour embedder, so search can be tested end to end offline.
"""

from __future__ import annotations

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging import Limits, decode_upload, normalize, normalize_decoded
from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.prepare import Prepared
from sightguard.telemetry.stages import StageClock
from tests.embedders import ColourEmbedder

VERSION = "rules-test;ocr=fake;classifier=none"
THRESHOLD = 0.5  # the scanner's default, for workers deciding a rescan
SUSPICIOUS = Finding("override_instructions", Source.OCR, ("native",), 0.9, "ignore previous")


def clean(data: bytes, limits: Limits) -> Prepared:
    upload = decode_upload(data, limits)
    ocr_text = "\n".join(upload.metadata_text)
    report = ScanReport(0.0, Verdict.CLEAN, (), VERSION, ocr_text)
    embedding = ColourEmbedder().embed_image(upload.image)
    return Prepared(normalize_decoded(upload), report, embedding)


def clean_without_embedder(data: bytes, limits: Limits) -> Prepared:
    """A worker configured with ``SIGHTGUARD_SEARCH__EMBEDDER=none``: text only."""
    prepared = clean(data, limits)
    return Prepared(prepared.normalized, prepared.report)


def suspicious(data: bytes, limits: Limits) -> Prepared:
    report = ScanReport(0.9, Verdict.QUARANTINED, (SUSPICIOUS,), VERSION, "ignore previous")
    return Prepared(normalize(data, limits), report)


IN_METADATA = Finding("override_instructions", Source.METADATA, (), 0.6, "ignore previous")


def suspicious_metadata(data: bytes, limits: Limits) -> Prepared:
    """Quarantined for text in the upload's metadata, which normalising strips (M14)."""
    report = ScanReport(0.6, Verdict.QUARANTINED, (IN_METADATA,), VERSION)
    return Prepared(normalize(data, limits), report)


def timed(data: bytes, limits: Limits) -> Prepared:
    """``clean`` with the stage timings the real ``prepare`` returns (nested: scan > OCR)."""
    clock = StageClock()
    with clock.stage("decode"):
        prepared = clean(data, limits)
    with clock.stage("scan"), clock.stage("scan.ocr.native"):
        pass
    return Prepared(prepared.normalized, prepared.report, prepared.embedding, clock.stages)


def too_slow(data: bytes, limits: Limits) -> Prepared:
    """What the sandbox raises when a scan outruns its time budget (a transient failure)."""
    raise SightGuardError(ErrorCode.RESOURCE_EXHAUSTED, "processing time limit reached")
