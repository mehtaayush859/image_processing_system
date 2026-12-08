"""Embedding types and ports. ``Embedding`` crosses the sandbox boundary, so it is plain data."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

EMBEDDING_DIM = 512  # CLIP ViT-B-32 projection size; the database column is vector(512)


@dataclass(frozen=True, slots=True)
class Embedding:
    """A unit-length vector and the model that produced it.

    Vectors are only comparable within one model: searches filter stored rows on ``model``.
    """

    model: str
    vector: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.vector) != EMBEDDING_DIM:
            raise ValueError(f"embedding must have {EMBEDDING_DIM} dimensions")


def unit_vector(values: Iterable[float]) -> tuple[float, ...]:
    """Scale to length 1 (cosine similarity = dot product); reject NaN, inf and zero vectors."""
    vector = tuple(float(v) for v in values)
    norm = math.sqrt(math.fsum(v * v for v in vector))
    if not math.isfinite(norm) or norm == 0.0:
        raise ValueError("embedding is not a finite, non-zero vector")
    return tuple(v / norm for v in vector)


class ImageEmbedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed_image(self, image: Image.Image) -> Embedding: ...


class TextEmbedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed_text(self, text: str) -> Embedding: ...
