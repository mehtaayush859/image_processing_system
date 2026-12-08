"""Render the image as a model would receive it (F3.1, the image-scaling attack AB10).

Uses Pillow's own ``resize`` with no ``reducing_gap``, so a view is pixel-identical to the
downscale a Pillow-based model pipeline performs. Other libraries' filters differ (Trail of Bits,
2025): configure the views to match the pipelines you feed.
"""

from __future__ import annotations

from PIL import Image

from sightguard.scan.model import Resample, View


def _fit(size: tuple[int, int], max_side: int) -> tuple[int, int]:
    w, h = size
    scale = max_side / max(w, h)
    return max(1, round(w * scale)), max(1, round(h * scale))


def render(image: Image.Image, view: View, max_ocr_side: int) -> Image.Image | None:
    """The RGB image for ``view``, or None if the view would not shrink the image.

    Alpha is dropped, not composited: that is what ``convert("RGB")`` in model pipelines does,
    so colour hidden under transparent pixels is exposed here too.
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if view.max_side is None:  # native, capped so OCR time stays bounded
        if max(rgb.size) <= max_ocr_side:
            return rgb
        return rgb.resize(_fit(rgb.size, max_ocr_side), Resample.BICUBIC.pillow)
    if max(rgb.size) <= view.max_side:
        return None  # nothing is downscaled, so the model sees the native view
    return rgb.resize(_fit(rgb.size, view.max_side), view.resample.pillow)
