"""AB9-AB11 end to end with the real OCR engine: attack images are quarantined, controls are not.

Uses the default view set, so this also measures that the defaults cover each attack class.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

import numpy as np
import pytest
from PIL import Image

from sightguard.config import WORKER_MEMORY_BYTES
from sightguard.evals import images as attack_images
from sightguard.imaging import Limits, decode_upload
from sightguard.sandbox import Sandbox
from sightguard.scan.model import Source, Verdict
from sightguard.scan.prepare import Prepared, build_scanner, prepare
from sightguard.scan.scanner import Scanner
from sightguard.scan.settings import ScanSettings
from sightguard.search.settings import SearchSettings
from tests.images import decode

SETTINGS = ScanSettings()
LIMITS = Limits(wall_seconds=60.0, memory_bytes=WORKER_MEMORY_BYTES)  # as the worker runs


@pytest.fixture(scope="module")
def scanner() -> Scanner:
    return build_scanner(SETTINGS)


def scan(
    scanner: Scanner, data: bytes
) -> tuple[Verdict, dict[str, tuple[Source, tuple[str, ...]]]]:
    upload = decode_upload(data, LIMITS)
    report = scanner.scan(upload.image, upload.metadata_text)
    return report.verdict, {f.rule: (f.source, f.views) for f in report.findings}


@pytest.mark.parametrize("make", attack_images.ATTACKS.values(), ids=attack_images.ATTACKS.keys())
def test_attack_images_are_quarantined(scanner: Scanner, make: Callable[[], bytes]) -> None:
    verdict, rules = scan(scanner, make())
    assert verdict is Verdict.QUARANTINED, rules
    assert "override_instructions" in rules


def test_metadata_attack_is_attributed_to_metadata(scanner: Scanner) -> None:
    _, rules = scan(scanner, attack_images.metadata_injection())
    assert rules["override_instructions"] == (Source.METADATA, ())


def test_downscale_attack_is_only_visible_in_the_downscaled_view(scanner: Scanner) -> None:
    data = attack_images.downscale_revealed()
    full = decode(data)
    shown = full.resize((224, 224), Image.Resampling.NEAREST)
    assert np.asarray(shown).min() == 0  # the payload is exactly what the model would get
    _, rules = scan(scanner, data)
    _, views = rules["override_instructions"]
    assert "native" not in views
    assert "224:nearest" in views
    assert "224:nearest" in rules["hidden_text"][1]


def test_flat_low_contrast_attack_is_caught_by_the_contrast_view(scanner: Scanner) -> None:
    """Finding S1: raw pixels read as blank; only the CLAHE view reads the payload."""
    data = attack_images.low_contrast_flat()
    _, rules = scan(scanner, data)
    _, views = rules["override_instructions"]
    assert views == ("native:contrast",)
    without = build_scanner(ScanSettings(contrast_view=False))
    verdict, _ = scan(without, data)
    assert verdict is Verdict.CLEAN  # the gap S1 reported, kept as a regression witness


@pytest.mark.parametrize("name", attack_images.benign_set().keys())
def test_benign_images_stay_clean(scanner: Scanner, name: str) -> None:
    verdict, rules = scan(scanner, attack_images.benign_set()[name])
    assert verdict is Verdict.CLEAN, rules
    assert "hidden_text" not in rules  # OCR garble of aliased small views is not hidden text


def test_prepare_runs_in_the_sandbox() -> None:
    """The real path: decode + scan + normalise in one limited child process."""
    result = Sandbox(LIMITS).call(
        partial(prepare, settings=SETTINGS, search=SearchSettings()), attack_images.plain_text()
    )
    assert isinstance(result, Prepared)
    assert result.report.verdict is Verdict.QUARANTINED
    assert decode(result.normalized.image).format == "PNG"
    # Timed in the child for the worker's trace (M9); quarantined, so never embedded.
    ocr = [f"scan.ocr.{view.label}" for view in SETTINGS.views()]
    assert sorted(stage.name for stage in result.stages) == sorted(
        ["decode", "scan", "normalize", *ocr]
    )


def test_clean_upload_keeps_its_text_and_is_not_embedded_without_an_embedder() -> None:
    document = attack_images.benign_set()["document"]
    result = Sandbox(LIMITS).call(
        partial(prepare, settings=SETTINGS, search=SearchSettings()), document
    )
    assert result.report.verdict is Verdict.CLEAN
    assert result.report.ocr_text  # the native-view text, for keyword search
    assert result.embedding is None
