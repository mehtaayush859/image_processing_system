"""Views: the image as each configured model would receive it (F3.1)."""

from __future__ import annotations

import pytest
from PIL import Image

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
