"""Search configuration (``SIGHTGUARD_SEARCH__*``), read by both the API and the ingest worker."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, Field, PositiveInt, model_validator


class SearchSettings(BaseModel):
    model_config = {"frozen": True}

    # "clip" embeds images in the worker and queries in the API (models via
    # scripts/fetch_models.py). "none" indexes OCR text only: search is keyword-only.
    embedder: Literal["none", "clip"] = "none"
    model_dir: Path | None = None  # holds clip/vision and clip/text
    threads: PositiveInt = 2  # onnxruntime intra-op threads per embedder
    candidates: int = Field(default=100, ge=10, le=1000)  # per ranker, before fusion
    # A text query's image hits need this cosine similarity: CLIP ranks *something* first even
    # for a word no image shows. Measured on clip-vit-b-32: unrelated pairs 0.12-0.25, matches
    # from 0.29 (docs/post-deploy-report.md). Keyword hits and "find similar" are not floored.
    min_similarity: float = Field(default=0.26, ge=0.0, le=1.0)
    rrf_k: PositiveInt = 60  # reciprocal rank fusion constant (Cormack et al., 2009)
    statement_timeout_ms: int = Field(default=2000, ge=100, le=60_000)  # bounds one search

    @model_validator(mode="after")
    def _embedder_needs_models(self) -> Self:
        if self.embedder != "none" and self.model_dir is None:
            raise ValueError("search.model_dir is required when search.embedder is set")
        return self
