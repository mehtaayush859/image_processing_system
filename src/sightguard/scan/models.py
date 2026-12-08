"""Model file integrity (SR-51): every model file is pinned by SHA-256 and checked before use.

The worker verifies all pins once at start-up and refuses to run on a mismatch; sandbox children
then load the verified files (read-only in the container image) without hashing them again.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_CHUNK = 1024 * 1024


class ModelIntegrityError(Exception):
    """A pinned model file is missing or does not match its SHA-256."""


@dataclass(frozen=True, slots=True)
class PinnedFile:
    path: str  # relative to the model directory
    sha256: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify(directory: Path, pins: Iterable[PinnedFile]) -> None:
    """Raise ``ModelIntegrityError`` unless every pinned file exists with its exact hash."""
    for pin in pins:
        path = directory / pin.path
        if not path.is_file():
            raise ModelIntegrityError(f"model file missing: {path}")
        if sha256_file(path) != pin.sha256:
            raise ModelIntegrityError(f"model file does not match its pinned SHA-256: {path}")
