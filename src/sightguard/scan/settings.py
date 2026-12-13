"""Scanner configuration (``SIGHTGUARD_SCAN__*``), read by the ingest worker."""

from __future__ import annotations

from itertools import product
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, Field, PositiveInt, model_validator

from sightguard.scan.model import Resample, View


class ScanSettings(BaseModel):
    model_config = {"frozen": True}

    # Risk at or above this quarantines the asset (SR-21).
    threshold: float = Field(default=0.5, gt=0.0, le=1.0)
    # Sizes models downscale to (longest side), each read with every resampler (F3.1, AB10).
    # Match them to the models actually fed; each view costs one OCR pass (~0.2 s).
    view_sizes: tuple[PositiveInt, ...] = (224, 336, 768, 1024)
    resamplers: tuple[Resample, ...] = (Resample.NEAREST, Resample.BICUBIC)
    # Also read the native view with local contrast equalised (CLAHE): catches faint text on a flat
    # background (finding S1). One more OCR pass per image.
    contrast_view: bool = True
    max_ocr_side: int = Field(default=2048, ge=64, le=8192)  # bounds OCR time on huge images
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)  # OCR lines below are noise
    ocr_threads: PositiveInt = 2  # per sandbox child; the worker runs several children
    classifier: Literal["none", "deberta"] = "none"
    model_dir: Path | None = None  # holds the classifier files (scripts/fetch_models.py)

    @model_validator(mode="after")
    def _classifier_needs_models(self) -> Self:
        if self.classifier != "none" and self.model_dir is None:
            raise ValueError("scan.model_dir is required when scan.classifier is set")
        return self

    def views(self) -> tuple[View, ...]:
        """Native first (then its contrast view, if on), then every size x resampler combination."""
        native = View(None, Resample.BICUBIC)
        contrast = (View(None, Resample.BICUBIC, contrast=True),) if self.contrast_view else ()
        scaled = (View(size, r) for size, r in product(self.view_sizes, self.resamplers))
        return (native, *contrast, *scaled)
