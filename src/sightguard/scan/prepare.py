"""The ingest step that runs in the sandbox child: decode, scan, embed, normalise (M3-M5).

One child does all of it, so untrusted pixels and raw metadata are only ever parsed under the
sandbox's rlimits and wall-clock kill, and the OCR/classifier/embedding engines are built fresh
per job (about 0.2 s each with the imports preloaded in the forkserver; see ``preload_modules``).
Only images the scanner found clean are embedded: quarantined ones never reach search (SR-22).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import onnxruntime as ort

from sightguard.imaging import Limits, Normalized, decode_upload, normalize_decoded
from sightguard.scan.model import ScanReport, Verdict
from sightguard.scan.models import verify
from sightguard.scan.ocr import RAPIDOCR_MODEL_DIR, RAPIDOCR_MODELS, RapidOcr
from sightguard.scan.scanner import Classifier, Scanner
from sightguard.scan.settings import ScanSettings
from sightguard.search.clip import CLIP_VISION_FILES, ClipImageEmbedder
from sightguard.search.embedder import Embedding, ImageEmbedder
from sightguard.search.settings import SearchSettings
from sightguard.telemetry.stages import Stage, StageClock

# Modules worth importing once in the forkserver, so each child starts with them loaded.
PRELOAD = ("sightguard.scan.prepare",)


@dataclass(frozen=True, slots=True)
class Prepared:
    normalized: Normalized
    report: ScanReport
    embedding: Embedding | None = None  # set only for clean images with an embedder configured
    stages: tuple[Stage, ...] = ()  # timings from the child, replayed as spans by the worker


def verify_models(settings: ScanSettings, search: SearchSettings) -> None:
    """Check every model file the child will load against its pin (SR-51). Run at start-up."""
    verify(RAPIDOCR_MODEL_DIR, RAPIDOCR_MODELS)
    if settings.classifier == "deberta" and settings.model_dir is not None:
        from sightguard.scan.classifier import DEBERTA_FILES  # noqa: PLC0415  # optional extra

        verify(settings.model_dir, DEBERTA_FILES)
    if search.embedder == "clip" and search.model_dir is not None:
        verify(search.model_dir, CLIP_VISION_FILES)


def build_scanner(settings: ScanSettings) -> Scanner:
    ort.disable_telemetry_events()  # opt out before any session exists; the service is offline
    cv2.setNumThreads(1)  # one image per child: a per-core pool only costs memory (RLIMIT_AS)
    classifier: Classifier | None = None
    if settings.classifier == "deberta" and settings.model_dir is not None:
        from sightguard.scan.classifier import DebertaClassifier  # noqa: PLC0415  # optional extra

        classifier = DebertaClassifier.load(settings.model_dir, settings.ocr_threads)
    return Scanner(settings, RapidOcr(settings.ocr_threads), classifier)


def build_embedder(search: SearchSettings) -> ImageEmbedder | None:
    if search.embedder == "clip" and search.model_dir is not None:
        return ClipImageEmbedder.load(search.model_dir, search.threads)
    return None


def prepare(
    data: bytes, limits: Limits, settings: ScanSettings, search: SearchSettings
) -> Prepared:
    """Decode within ``limits``, scan the pixels and metadata, embed if clean, re-encode."""
    clock = StageClock()
    with clock.stage("decode"):
        upload = decode_upload(data, limits)
    with clock.stage("scan"):
        report = build_scanner(settings).scan(upload.image, upload.metadata_text, clock)
    embedding = None
    if report.verdict is Verdict.CLEAN and (embedder := build_embedder(search)) is not None:
        with clock.stage("embed"):
            embedding = embedder.embed_image(upload.image)
    with clock.stage("normalize"):
        normalized = normalize_decoded(upload)
    return Prepared(normalized, report, embedding, clock.stages)
