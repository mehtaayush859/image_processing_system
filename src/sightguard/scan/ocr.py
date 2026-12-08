"""RapidOCR adapter (ADR-0004): PP-OCRv6 small detection + recognition on onnxruntime, CPU only.

The models ship inside the ``rapidocr`` wheel and are pinned here by SHA-256. Paths are passed
explicitly: left to itself, RapidOCR downloads a model whose hash does not match, and fetches
images given as URL strings. We only ever hand it a pixel array, so it never touches the network.
"""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import numpy as np
import rapidocr
from PIL import Image
from rapidocr.utils.output import RapidOCROutput

from sightguard.scan.model import TextLine
from sightguard.scan.models import PinnedFile

RAPIDOCR_MODEL_DIR = Path(rapidocr.__file__).parent / "models"
DETECTOR = PinnedFile(
    "PP-OCRv6_det_small.onnx", "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"
)
RECOGNIZER = PinnedFile(
    "PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"
)
RAPIDOCR_MODELS = (DETECTOR, RECOGNIZER)


class RapidOcr:
    """Reads text lines from an image. Build it inside the sandbox child (it holds ORT sessions)."""

    def __init__(self, threads: int, model_dir: Path = RAPIDOCR_MODEL_DIR) -> None:
        self.name = f"rapidocr-{version('rapidocr')}/PP-OCRv6-small"
        self._engine = rapidocr.RapidOCR(
            params={
                "Global.log_level": "critical",
                "Global.use_cls": False,  # rotated-180 text is rare; skipping saves a model
                "Det.model_path": str(model_dir / DETECTOR.path),
                "Rec.model_path": str(model_dir / RECOGNIZER.path),
                "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )

    def read(self, image: Image.Image) -> list[TextLine]:
        result = self._engine(np.asarray(image.convert("RGB")))
        if not isinstance(result, RapidOCROutput) or result.txts is None or result.scores is None:
            return []  # no text found
        return [
            TextLine(text, float(score))
            for text, score in zip(result.txts, result.scores, strict=True)
        ]
