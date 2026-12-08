"""Model integrity (SR-51): a missing or altered model file stops the worker before it starts."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from sightguard.scan.models import ModelIntegrityError, PinnedFile, verify
from sightguard.scan.prepare import verify_models
from sightguard.scan.settings import ScanSettings
from sightguard.search.settings import SearchSettings


def pin(directory: Path, name: str, data: bytes) -> PinnedFile:
    (directory / name).write_bytes(data)
    return PinnedFile(name, hashlib.sha256(data).hexdigest())


def test_matching_files_verify(tmp_path: Path) -> None:
    verify(tmp_path, [pin(tmp_path, "a.onnx", b"weights"), pin(tmp_path, "b.json", b"{}")])


def test_a_tampered_file_is_refused(tmp_path: Path) -> None:
    pinned = pin(tmp_path, "a.onnx", b"weights")
    (tmp_path / "a.onnx").write_bytes(b"backdoored weights")
    with pytest.raises(ModelIntegrityError, match="pinned SHA-256"):
        verify(tmp_path, [pinned])


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ModelIntegrityError, match="missing"):
        verify(tmp_path, [PinnedFile("a.onnx", "0" * 64)])


def test_bundled_ocr_models_match_their_pins() -> None:
    verify_models(
        ScanSettings(), SearchSettings()
    )  # the installed rapidocr wheel ships exactly what we pinned


def test_an_enabled_classifier_without_its_files_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ModelIntegrityError, match="missing"):
        verify_models(ScanSettings(classifier="deberta", model_dir=tmp_path), SearchSettings())


def test_an_enabled_embedder_without_its_files_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ModelIntegrityError, match="missing"):
        verify_models(ScanSettings(), SearchSettings(embedder="clip", model_dir=tmp_path))
