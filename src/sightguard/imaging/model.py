"""Typed transform request/result and the limits that bound every request."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from PIL import Image


class Axis(StrEnum):
    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"


@dataclass(frozen=True, slots=True)
class Flip:
    axis: Axis


@dataclass(frozen=True, slots=True)
class Rotate:
    """Positive degrees rotate clockwise; the canvas expands to fit."""

    degrees_cw: int


@dataclass(frozen=True, slots=True)
class Grayscale:
    pass


@dataclass(frozen=True, slots=True)
class Resize:
    width: int
    height: int


type Op = Flip | Rotate | Grayscale | Resize

DEFAULT_THUMBNAIL_SIDE = 256


@dataclass(frozen=True, slots=True)
class Thumbnail:
    """Aspect-preserving thumbnail that fits inside the box; never upscales."""

    max_width: int = DEFAULT_THUMBNAIL_SIDE
    max_height: int = DEFAULT_THUMBNAIL_SIDE


@dataclass(frozen=True, slots=True)
class TransformSpec:
    ops: tuple[Op, ...] = ()
    thumbnail: Thumbnail | None = None


@dataclass(frozen=True, slots=True)
class TransformResult:
    image: bytes  # PNG, metadata stripped
    thumbnail: bytes | None
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Normalized:
    """An upload made safe to store: PNG without metadata, plus the allowlisted metadata (F2.4)."""

    image: bytes
    width: int
    height: int
    captured_at: datetime | None  # EXIF DateTimeOriginal (camera-local time, no zone)


@dataclass(frozen=True, slots=True)
class DecodedUpload:
    """An upload decoded inside the sandbox, before it is re-encoded for storage.

    ``metadata_text`` holds the text-bearing metadata (capped) so the injection scanner can read
    it (F3.3); it is never stored or returned to callers.
    """

    image: Image.Image  # first frame, EXIF orientation applied, PNG-compatible mode
    captured_at: datetime | None
    metadata_text: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-request resource bounds (SR-03..SR-06). Defaults come from docs/02-requirements."""

    max_bytes: int = 10 * 1024 * 1024
    max_pixels: int = 25_000_000
    max_side: int = 8192
    max_ops: int = 10
    max_rotate_degrees: int = 360
    # Encoded output (image + thumbnail). Resizing up turns a small upload into a large PNG,
    # and the REST response is base64 JSON on top of that (R7: 6.8 MB in -> 82 MB out). A
    # max_pixels photo is about 45 MB as PNG; noise at that size reaches about 100 MB.
    max_output_bytes: int = 48 * 1024 * 1024
    # Sandbox (per child process)
    wall_seconds: float = 30.0
    cpu_seconds: int = 20
    memory_bytes: int = 1536 * 1024 * 1024
    max_concurrency: int = 4
    queue_seconds: float = 5.0
