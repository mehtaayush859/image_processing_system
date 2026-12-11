"""RAG configuration (``SIGHTGUARD_RAG__*``): how much of the caller's data one answer may use."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, Field, model_validator


class RagSettings(BaseModel):
    model_config = {"frozen": True}

    top_k: int = Field(default=5, ge=1, le=20)  # assets retrieved per question
    max_source_chars: int = Field(default=1500, ge=100, le=4000)  # OCR text kept per asset
    max_context_chars: int = Field(default=6000, ge=500, le=50_000)  # all sources together
    max_concurrent: int = Field(default=2, ge=1, le=64)  # answers generated at once; more → busy

    @model_validator(mode="after")
    def _one_source_fits(self) -> Self:
        if self.max_source_chars > self.max_context_chars:
            raise ValueError("rag.max_source_chars must not exceed rag.max_context_chars")
        return self
