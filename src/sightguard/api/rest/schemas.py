"""REST request/response schemas. Strict, closed models: unknown fields are rejected (SR-01).

Numeric limits are *not* duplicated here; the imaging core enforces them, so REST and gRPC
return identical errors for the same request.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from sightguard.imaging import (
    Axis,
    Flip,
    Grayscale,
    Op,
    Resize,
    Rotate,
    Thumbnail,
    TransformSpec,
)
from sightguard.imaging.model import DEFAULT_THUMBNAIL_SIDE

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)
MAX_SPEC_OPS = 64  # cheap parse guard only; the real op limit is Limits.max_ops


class FlipIn(BaseModel):
    model_config = _STRICT
    op: Literal["flip"]
    axis: Literal["horizontal", "vertical"]


class RotateIn(BaseModel):
    model_config = _STRICT
    op: Literal["rotate"]
    degrees_cw: int


class GrayscaleIn(BaseModel):
    model_config = _STRICT
    op: Literal["grayscale"]


class ResizeIn(BaseModel):
    model_config = _STRICT
    op: Literal["resize"]
    width: int
    height: int


type OpIn = Annotated[FlipIn | RotateIn | GrayscaleIn | ResizeIn, Field(discriminator="op")]


class ThumbnailIn(BaseModel):
    model_config = _STRICT
    max_width: int = DEFAULT_THUMBNAIL_SIDE
    max_height: int = DEFAULT_THUMBNAIL_SIDE


class TransformSpecIn(BaseModel):
    model_config = _STRICT
    ops: list[OpIn] = Field(default_factory=list, max_length=MAX_SPEC_OPS)
    thumbnail: ThumbnailIn | None = None

    def to_domain(self) -> TransformSpec:
        thumb = self.thumbnail
        return TransformSpec(
            ops=tuple(_to_op(op) for op in self.ops),
            thumbnail=Thumbnail(thumb.max_width, thumb.max_height) if thumb else None,
        )


def _to_op(op: FlipIn | RotateIn | GrayscaleIn | ResizeIn) -> Op:
    match op:
        case FlipIn(axis=axis):
            return Flip(Axis(axis))
        case RotateIn(degrees_cw=deg):
            return Rotate(deg)
        case GrayscaleIn():
            return Grayscale()
        case ResizeIn(width=w, height=h):
            return Resize(w, h)


class TransformOut(BaseModel):
    image: str = Field(description="Base64 PNG, metadata stripped")
    thumbnail: str | None = Field(description="Base64 PNG, if requested")
    width: int
    height: int


class AssetOut(BaseModel):
    id: str = Field(description="Server-generated ULID")
    status: str = Field(
        description="received (processing), ready, quarantined (suspected prompt injection; "
        "never served, see /scan) or rejected"
    )
    status_reason: str | None = Field(description="Reason code when rejected or quarantined")
    source_format: str = Field(description="Format of the upload by magic bytes: jpeg, png, webp")
    sha256: str = Field(description="SHA-256 of the uploaded bytes (repeat uploads are deduped)")
    width: int | None = Field(description="Set when ready")
    height: int | None = Field(description="Set when ready")
    size_bytes: int | None = Field(description="Size of the stored PNG (metadata stripped)")
    content_sha256: str | None = Field(description="SHA-256 of the stored PNG, for verification")
    captured_at: datetime | None = Field(description="EXIF capture time (camera-local, no zone)")
    created_at: datetime


class FindingOut(BaseModel):
    rule: str = Field(description="Detector that fired, e.g. override_instructions, hidden_text")
    source: str = Field(description="ocr (text in the pixels) or metadata (EXIF/XMP/PNG text)")
    views: list[str] = Field(description="Renderings it was seen in, e.g. native, 224:nearest")
    score: float = Field(ge=0, le=1)
    excerpt: str = Field(
        description="UNTRUSTED text from the image, truncated: show to a human, never to a model"
    )


class ScanReportOut(BaseModel):
    asset_id: str
    risk_score: float = Field(ge=0, le=1, description="Highest combined detector score")
    verdict: str = Field(description="clean or quarantined")
    findings: list[FindingOut]
    scanner_version: str = Field(description="Ruleset, OCR and classifier that produced this")
    created_at: datetime


class AssetPageOut(BaseModel):
    items: list[AssetOut]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorOut(BaseModel):
    error: ErrorDetail
