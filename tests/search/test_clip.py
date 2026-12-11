"""CLIP adapters: preprocessing, feeds and normalisation with fake sessions; the real model if
present (``SIGHTGUARD_TEST_MODEL_DIR``, see ``scripts/fetch_models.py``; skipped in CI)."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from pydantic import ValidationError

from sightguard.config import WORKER_MEMORY_BYTES
from sightguard.imaging import Limits
from sightguard.sandbox import Sandbox
from sightguard.scan.models import ModelIntegrityError, verify
from sightguard.scan.prepare import prepare
from sightguard.scan.settings import ScanSettings
from sightguard.search.clip import (
    CLIP_MODEL,
    CLIP_TEXT_FILES,
    CLIP_VISION_FILES,
    INPUT_SIDE,
    MEAN,
    STD,
    ClipImageEmbedder,
    preprocess,
)
from sightguard.search.embedder import EMBEDDING_DIM, Embedding, unit_vector
from sightguard.search.service import load_text_embedder
from sightguard.search.settings import SearchSettings
from sightguard.evals.images import plain_text
from tests.images import encode

MODEL_DIR_ENV = "SIGHTGUARD_TEST_MODEL_DIR"


class FakeSession:
    """Records its feeds and returns a fixed, unnormalised 512-d output."""

    def __init__(self, output_name: str) -> None:
        self.output_name = output_name
        self.feeds: list[Mapping[str, NDArray[Any]]] = []

    def run(
        self, output_names: list[str] | None, input_feed: Mapping[str, NDArray[Any]]
    ) -> list[NDArray[np.float32]]:
        assert output_names == [self.output_name]
        self.feeds.append(input_feed)
        return [np.full((1, EMBEDDING_DIM), 3.0, dtype=np.float32)]


def test_preprocess_resizes_the_short_side_and_centre_crops() -> None:
    img = Image.new("RGB", (448, 224), (255, 0, 0))
    ImageDraw.Draw(img).rectangle((0, 0, 111, 223), fill=(0, 0, 255))  # left quarter: cropped away
    tensor = preprocess(img)
    assert tensor.shape == (1, 3, INPUT_SIDE, INPUT_SIDE)
    assert tensor.dtype == np.float32
    red = (np.array([1.0, 0.0, 0.0], dtype=np.float32) - MEAN) / STD
    assert np.allclose(tensor[0, :, INPUT_SIDE // 2, 0], red, atol=1e-5)


@pytest.mark.parametrize("mode", ["L", "RGBA", "P"])
def test_preprocess_accepts_every_stored_mode(mode: str) -> None:
    assert preprocess(Image.new(mode, (10, 500))).shape == (1, 3, INPUT_SIDE, INPUT_SIDE)


def test_image_embedder_feeds_pixels_and_normalises() -> None:
    session = FakeSession("image_embeds")
    embedding = ClipImageEmbedder(session).embed_image(Image.new("RGB", (300, 200)))
    assert list(session.feeds[0]) == ["pixel_values"]
    assert embedding.model == CLIP_MODEL
    assert math.isclose(sum(v * v for v in embedding.vector), 1.0)


@dataclass
class FakeEncoding:
    ids: list[int]
    attention_mask: list[int]


class FakeEncoder:
    def encode(self, sequence: str) -> FakeEncoding:
        ids = [49406, *(len(w) for w in sequence.split()), 49407]
        return FakeEncoding(ids, [1] * len(ids))


def test_text_embedder_feeds_ids_and_mask_as_int64() -> None:
    clip_text = pytest.importorskip("sightguard.search.clip_text")  # extra "search"
    session = FakeSession("text_embeds")
    embedding = clip_text.ClipTextEmbedder(FakeEncoder(), session).embed_text("red car")
    feed = session.feeds[0]
    assert feed["input_ids"].tolist() == [[49406, 3, 3, 49407]]
    assert feed["attention_mask"].tolist() == [[1, 1, 1, 1]]
    assert feed["input_ids"].dtype == np.int64
    assert math.isclose(sum(v * v for v in embedding.vector), 1.0)


@pytest.mark.parametrize("values", [[0.0] * EMBEDDING_DIM, [math.nan] * EMBEDDING_DIM])
def test_degenerate_vectors_are_refused(values: list[float]) -> None:
    with pytest.raises(ValueError, match="finite"):
        unit_vector(values)


def test_embeddings_must_have_the_column_dimension() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        Embedding("m", (1.0, 0.0))


def test_embedder_needs_a_model_dir() -> None:
    with pytest.raises(ValidationError, match="model_dir"):
        SearchSettings(embedder="clip")


# --- the real model (opt-in) ----------------------------------------------------------------


@pytest.fixture(scope="module")
def model_dir() -> Path:
    raw = os.environ.get(MODEL_DIR_ENV)
    if not raw:
        pytest.skip(f"{MODEL_DIR_ENV} not set (run scripts/fetch_models.py)")
    directory = Path(raw)
    verify(directory, (*CLIP_VISION_FILES, *CLIP_TEXT_FILES))
    return directory


def _cosine(a: Embedding, b: Embedding) -> float:
    return sum(x * y for x, y in zip(a.vector, b.vector, strict=True))


def test_real_clip_matches_text_to_the_right_image(model_dir: Path) -> None:
    clip_text = pytest.importorskip("sightguard.search.clip_text")
    images = ClipImageEmbedder.load(model_dir, threads=2)
    texts = clip_text.ClipTextEmbedder.load(model_dir, threads=2)
    circle = Image.new("RGB", (500, 500), "white")
    ImageDraw.Draw(circle).ellipse((100, 100, 400, 400), fill="green")
    corpus = {"red": Image.new("RGB", (640, 480), "red"), "circle": circle}
    embedded = {name: images.embed_image(img) for name, img in corpus.items()}
    for query, expected in [("a plain red image", "red"), ("a green circle", "circle")]:
        q = texts.embed_text(query)
        assert max(embedded, key=lambda n: _cosine(q, embedded[n])) == expected


def test_real_clip_truncates_long_queries(model_dir: Path) -> None:
    clip_text = pytest.importorskip("sightguard.search.clip_text")
    texts = clip_text.ClipTextEmbedder.load(model_dir, threads=1)
    assert len(texts.embed_text("whiteboard " * 500).vector) == EMBEDDING_DIM


def test_real_clip_embeds_clean_images_inside_the_sandbox(model_dir: Path) -> None:
    search = SearchSettings(embedder="clip", model_dir=model_dir)
    limits = Limits(wall_seconds=60.0, memory_bytes=WORKER_MEMORY_BYTES)
    preparer = partial(prepare, settings=ScanSettings(), search=search)
    clean = Sandbox(limits).call(preparer, encode(Image.new("RGB", (320, 240), "blue")))
    hostile = Sandbox(limits).call(preparer, plain_text())
    assert clean.embedding is not None
    assert clean.embedding.model == CLIP_MODEL
    assert hostile.embedding is None  # quarantined: never embedded (SR-22)


def test_the_api_loads_no_query_embedder_by_default() -> None:
    assert load_text_embedder(SearchSettings()) is None


def test_the_api_refuses_to_start_on_a_missing_or_tampered_text_model(tmp_path: Path) -> None:
    with pytest.raises(ModelIntegrityError, match="missing"):
        load_text_embedder(SearchSettings(embedder="clip", model_dir=tmp_path))
    for pin in CLIP_TEXT_FILES:
        (tmp_path / pin.path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / pin.path).write_bytes(b"not the pinned model")
    with pytest.raises(ModelIntegrityError, match="pinned SHA-256"):  # SR-51
        load_text_embedder(SearchSettings(embedder="clip", model_dir=tmp_path))
