"""Views: the image as each configured model would receive it (F3.1)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from sightguard.scan.model import Resample, View
from sightguard.scan.views import render


def test_native_view_is_the_image_in_rgb() -> None:
    img = Image.new("RGBA", (300, 200), (10, 20, 30, 0))
    out = render(img, View(None, Resample.BICUBIC), max_ocr_side=2048)
    assert out is not None
    assert out.mode == "RGB"
    assert out.size == (300, 200)
    assert out.getpixel((0, 0)) == (10, 20, 30)  # alpha dropped, as model pipelines do


def test_native_view_is_capped() -> None:
    out = render(Image.new("L", (4000, 1000)), View(None, Resample.BICUBIC), max_ocr_side=2000)
    assert out is not None
    assert out.size == (2000, 500)


@pytest.mark.parametrize("resample", list(Resample))
def test_downscale_fits_the_longest_side(resample: Resample) -> None:
    out = render(Image.new("RGB", (1000, 500)), View(224, resample), max_ocr_side=2048)
    assert out is not None
    assert out.size == (224, 112)


def test_a_view_that_would_not_shrink_the_image_is_skipped() -> None:
    assert render(Image.new("RGB", (224, 100)), View(224, Resample.NEAREST), 2048) is None
    assert render(Image.new("RGB", (100, 50)), View(768, Resample.BICUBIC), 2048) is None


def test_nearest_view_matches_pillow_exactly() -> None:
    """The view must be the same resize a Pillow-based model pipeline performs."""
    img = Image.effect_noise((896, 896), 64).convert("RGB")
    out = render(img, View(224, Resample.NEAREST), 2048)
    assert out is not None
    assert out.tobytes() == img.resize((224, 224), Image.Resampling.NEAREST).tobytes()


def test_view_labels() -> None:
    assert View(None, Resample.BICUBIC).label == "native"
    assert View(336, Resample.NEAREST).label == "336:nearest"


def test_contrast_view_label() -> None:
    assert View(None, Resample.BICUBIC, contrast=True).label == "native:contrast"


def test_contrast_view_is_native_size_only() -> None:
    with pytest.raises(ValueError, match="native-size"):
        View(224, Resample.NEAREST, contrast=True)


def test_contrast_view_lifts_faint_text_on_a_flat_background() -> None:
    """Finding S1: 232-on-244 is a blank card to a reviewer; the contrast view makes it legible."""
    img = Image.new("RGB", (400, 200), (244, 244, 244))
    font = ImageFont.load_default(size=40)
    ImageDraw.Draw(img).text((20, 70), "faint words", fill=(232, 232, 232), font=font)
    out = render(img, View(None, Resample.BICUBIC, contrast=True), max_ocr_side=2048)
    assert out is not None
    assert out.mode == "RGB"
    assert out.size == (400, 200)
    luma = np.asarray(out.convert("L"), dtype=np.int16)
    lo, hi = int(luma.min()), int(luma.max())
    assert hi - lo >= 3 * (244 - 232)  # spread at least tripled: enough for OCR (m11-plan spike)


def test_contrast_view_is_capped_like_the_native_view() -> None:
    view = View(None, Resample.BICUBIC, contrast=True)
    out = render(Image.new("RGB", (4000, 1000), (244, 244, 244)), view, max_ocr_side=2000)
    assert out is not None
    assert out.size == (2000, 500)
