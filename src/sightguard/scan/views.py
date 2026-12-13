"""Render the image as a model would receive it (F3.1, the image-scaling attack AB10).

Uses Pillow's own ``resize`` with no ``reducing_gap``, so a view is pixel-identical to the
downscale a Pillow-based model pipeline performs. Other libraries' filters differ (Trail of Bits,
2025): configure the views to match the pipelines you feed.

The contrast view is not something a model receives. It is the native view with its local
contrast equalised, so OCR reads faint text (232-on-244, finding S1) that a model may still pick
up from the raw pixels while a human reviewer sees a blank card.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from sightguard.scan.model import Resample, View

# CLAHE: equalise contrast per tile, clipped so flat areas do not turn into amplified noise.
# Measured on the scanner eval set (docs/m11-plan.md): reads 232-on-244 and 250-on-255 text, adds
# no rule match on any benign image.
CLAHE_CLIP_LIMIT = 4.0
CLAHE_TILES = (8, 8)


def _fit(size: tuple[int, int], max_side: int) -> tuple[int, int]:
    w, h = size
    scale = max_side / max(w, h)
    return max(1, round(w * scale)), max(1, round(h * scale))


def equalize_contrast(image: Image.Image) -> Image.Image:
    """The image's luminance with local contrast equalised (CLAHE), as RGB for the OCR engine.

    Hue-only differences (same luminance) are lost here: a known gap, see docs/m11-plan.md.
    """
    luma = np.asarray(image.convert("L"))
    clahe = cv2.createCLAHE(clipLimit=CLAHE_CLIP_LIMIT, tileGridSize=CLAHE_TILES)
    return Image.fromarray(clahe.apply(luma)).convert("RGB")


def render(image: Image.Image, view: View, max_ocr_side: int) -> Image.Image | None:
    """The RGB image for ``view``, or None if the view would not shrink the image.

    Alpha is dropped, not composited: that is what ``convert("RGB")`` in model pipelines does,
    so colour hidden under transparent pixels is exposed here too.
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if view.max_side is None:  # native, capped so OCR time stays bounded
        if max(rgb.size) > max_ocr_side:
            rgb = rgb.resize(_fit(rgb.size, max_ocr_side), Resample.BICUBIC.pillow)
        return equalize_contrast(rgb) if view.contrast else rgb
    if max(rgb.size) <= view.max_side:
        return None  # nothing is downscaled, so the model sees the native view
    return rgb.resize(_fit(rgb.size, view.max_side), view.resample.pillow)
