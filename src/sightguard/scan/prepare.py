"""The ingest step that runs in the sandbox child: decode, scan, normalise (M3 + M4).

One child does all three, so untrusted pixels and raw metadata are only ever parsed under the
sandbox's rlimits and wall-clock kill, and the OCR/classifier engines are built fresh per job
(about 0.2 s with the imports preloaded in the forkserver; see ``preload_modules``).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import onnxruntime as ort

from sightguard.imaging import Limits, Normalized, decode_upload, normalize_decoded
from sightguard.scan.model import ScanReport
from sightguard.scan.models import verify
from sightguard.scan.ocr import RAPIDOCR_MODEL_DIR, RAPIDOCR_MODELS, RapidOcr
from sightguard.scan.scanner import Classifier, Scanner
from sightguard.scan.settings import ScanSettings

# Modules worth importing once in the forkserver, so each child starts with them loaded.
PRELOAD = ("sightguard.scan.prepare",)


@dataclass(frozen=True, slots=True)
class Prepared:
    normalized: Normalized
    report: ScanReport


def verify_models(settings: ScanSettings) -> None:
    """Check every model file the scanner will load against its pin (SR-51). Run at start-up."""
    verify(RAPIDOCR_MODEL_DIR, RAPIDOCR_MODELS)
    if settings.classifier == "deberta" and settings.model_dir is not None:
        from sightguard.scan.classifier import DEBERTA_FILES  # noqa: PLC0415  # optional extra

        verify(settings.model_dir, DEBERTA_FILES)


def build_scanner(settings: ScanSettings) -> Scanner:
    ort.disable_telemetry_events()  # opt out before any session exists; the service is offline
    cv2.setNumThreads(1)  # one image per child: a per-core pool only costs memory (RLIMIT_AS)
    classifier: Classifier | None = None
    if settings.classifier == "deberta" and settings.model_dir is not None:
        from sightguard.scan.classifier import DebertaClassifier  # noqa: PLC0415  # optional extra

        classifier = DebertaClassifier.load(settings.model_dir, settings.ocr_threads)
    return Scanner(settings, RapidOcr(settings.ocr_threads), classifier)


def prepare(data: bytes, limits: Limits, settings: ScanSettings) -> Prepared:
    """Decode within ``limits``, scan the pixels and metadata, then re-encode for storage."""
    upload = decode_upload(data, limits)
    report = build_scanner(settings).scan(upload.image, upload.metadata_text)
    return Prepared(normalize_decoded(upload), report)
