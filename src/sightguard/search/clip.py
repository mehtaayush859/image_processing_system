"""CLIP ViT-B-32 image tower on onnxruntime, plus the pins for both towers (ADR-0014).

ONNX exports of ``openai/clip-vit-base-patch32`` by Qdrant (MIT), pinned by revision and SHA-256
(SR-51) and fetched by ``scripts/fetch_models.py``. Preprocessing follows the export's
``preprocessor_config.json``: shortest side to 224 (bicubic), centre crop 224x224, scale to 0..1,
normalise with the CLIP mean/std, channels first. No fastembed: it adds dependencies and
downloads models at runtime, which this service never does.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, Self

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray
from PIL import Image

from sightguard.scan.models import PinnedFile
from sightguard.search.embedder import Embedding, unit_vector

VISION_REPO = "Qdrant/clip-ViT-B-32-vision"
VISION_REVISION = "e0c24ed0fa57fa3e4f97f30de74c51d944036ace"
TEXT_REPO = "Qdrant/clip-ViT-B-32-text"
TEXT_REVISION = "48ca1db27cb4063eb311ec2aa7f087a808112876"
VISION_SUBDIR = "clip/vision"
TEXT_SUBDIR = "clip/text"
# SHA-256 computed 2026-12-08; equal to the Hub's LFS oids (model.onnx) and git blob IDs (json).
CLIP_VISION_FILES = (
    PinnedFile(
        f"{VISION_SUBDIR}/model.onnx",
        "c68d3d9a200ddd2a8c8a5510b576d4c94d1ae383bf8b36dd8c084f94e1fb4d63",
    ),
)
CLIP_TEXT_FILES = (
    PinnedFile(
        f"{TEXT_SUBDIR}/model.onnx",
        "4dbe762b11e36488304471e439cde89da053ad7acaddbf9e096745d142ec8d8b",
    ),
    PinnedFile(
        f"{TEXT_SUBDIR}/tokenizer.json",
        "b68d571997a1f81bf521fb73806740ddb91e4ed6666cb6e996c066bb289cf55b",
    ),
)
# Both towers share one embedding space; stored vectors are only compared with this exact pair.
CLIP_MODEL = f"clip-vit-b-32@{VISION_REVISION[:8]}+{TEXT_REVISION[:8]}"

INPUT_SIDE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


class Session(Protocol):
    """The part of ``onnxruntime.InferenceSession`` the embedders use (fakes in tests)."""

    def run(
        self, output_names: list[str] | None, input_feed: Mapping[str, NDArray[Any]]
    ) -> list[NDArray[np.float32]]: ...


def open_session(path: Path, threads: int) -> Session:
    """A CPU-only session on a verified model file (``verify_models`` checks pins at start-up)."""
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    session: Session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    return session


def preprocess(image: Image.Image) -> NDArray[np.float32]:
    """The ``[1, 3, 224, 224]`` float tensor the vision tower expects."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    scale = INPUT_SIDE / min(width, height)
    size = (max(INPUT_SIDE, round(width * scale)), max(INPUT_SIDE, round(height * scale)))
    resized = rgb.resize(size, Image.Resampling.BICUBIC)
    left, top = (size[0] - INPUT_SIDE) // 2, (size[1] - INPUT_SIDE) // 2
    cropped = resized.crop((left, top, left + INPUT_SIDE, top + INPUT_SIDE))
    pixels = (np.asarray(cropped, dtype=np.float32) / 255.0 - MEAN) / STD
    # Already float32 (all operands are); the cast states it for mypy, whose numpy stubs widen it.
    return pixels.astype(np.float32, copy=False).transpose(2, 0, 1)[np.newaxis]


class ClipImageEmbedder:
    """Embeds decoded images. Build it inside the sandbox child (it holds an ORT session)."""

    model = CLIP_MODEL

    def __init__(self, session: Session) -> None:
        self._session = session

    @classmethod
    def load(cls, model_dir: Path, threads: int) -> Self:
        return cls(open_session(model_dir / CLIP_VISION_FILES[0].path, threads))

    def embed_image(self, image: Image.Image) -> Embedding:
        output = self._session.run(["image_embeds"], {"pixel_values": preprocess(image)})
        return Embedding(self.model, unit_vector(output[0][0].tolist()))
