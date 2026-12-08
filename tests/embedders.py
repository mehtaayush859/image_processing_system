"""A deterministic stand-in for CLIP: images embed as their mean colour, text as colour words.

It shares one space between images and text like CLIP does, so ranking through pgvector can be
tested offline: a query "blue" must rank a blue image first. Module level: it pickles.
"""

from __future__ import annotations

from PIL import Image, ImageStat

from sightguard.search.embedder import EMBEDDING_DIM, Embedding, unit_vector

FAKE_MODEL = "fake-colour"
COLOURS = {"red": 0, "green": 1, "blue": 2}
_OTHER = 3  # a dimension every vector has a little of, so none is zero


def _vector(weights: dict[int, float]) -> tuple[float, ...]:
    return unit_vector(weights.get(i, 0.0) for i in range(EMBEDDING_DIM))


class ColourEmbedder:
    model = FAKE_MODEL

    def embed_image(self, image: Image.Image) -> Embedding:
        red, green, blue = ImageStat.Stat(image.convert("RGB")).mean
        return Embedding(self.model, _vector({0: red, 1: green, 2: blue, _OTHER: 1.0}))

    def embed_text(self, text: str) -> Embedding:
        weights = {COLOURS[w]: 1.0 for w in text.lower().split() if w in COLOURS}
        return Embedding(self.model, _vector(weights or {_OTHER: 1.0}))
