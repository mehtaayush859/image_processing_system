"""Scanner data types. Plain frozen dataclasses: they cross the sandbox boundary by pickling."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from PIL import Image


class Resample(StrEnum):
    """Downscaling filters model pipelines use; each one hides a different pixel subset."""

    NEAREST = "nearest"
    BILINEAR = "bilinear"
    BICUBIC = "bicubic"

    @property
    def pillow(self) -> Image.Resampling:
        return Image.Resampling[self.name]


class Source(StrEnum):
    """Provenance of the text a finding is about (F3.4)."""

    OCR = "ocr"
    METADATA = "metadata"


class Verdict(StrEnum):
    CLEAN = "clean"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class View:
    """One way a model might receive the image: native, or fitted into a square of ``max_side``."""

    max_side: int | None  # None: native size (capped by ScanSettings.max_ocr_side)
    resample: Resample

    @property
    def label(self) -> str:
        return "native" if self.max_side is None else f"{self.max_side}:{self.resample}"


@dataclass(frozen=True, slots=True)
class TextLine:
    text: str
    confidence: float  # 0..1, from the OCR engine


@dataclass(frozen=True, slots=True)
class Finding:
    """Why the scanner raised the risk. ``excerpt`` is untrusted image text: show, never obey."""

    rule: str
    source: Source
    views: tuple[str, ...]  # view labels where it was seen; empty for metadata
    score: float
    excerpt: str


@dataclass(frozen=True, slots=True)
class ScanReport:
    risk_score: float  # 0..1
    verdict: Verdict
    findings: tuple[Finding, ...]  # highest score first
    scanner_version: str
    # Native-view OCR text (untrusted, capped) for keyword search (M5). Indexed only for clean
    # assets; not part of the stored report.
    ocr_text: str = ""
