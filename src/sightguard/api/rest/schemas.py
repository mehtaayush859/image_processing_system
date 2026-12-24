"""REST request/response schemas. Strict, closed models: unknown fields are rejected (SR-01).

Numeric limits are *not* duplicated here; the imaging core enforces them, so REST and gRPC
return identical errors for the same request.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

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
    views: list[str] = Field(
        description="Renderings it was seen in, e.g. native, native:contrast, 224:nearest"
    )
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
    review_requested_at: datetime | None = Field(
        description="When you asked for a review of this quarantine; cleared once it is rescanned"
    )


class ReviewOut(BaseModel):
    asset_id: str
    requested_at: datetime = Field(description="When the review was first requested")


class AssetPageOut(BaseModel):
    items: list[AssetOut]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorOut(BaseModel):
    error: ErrorDetail


class SearchIn(BaseModel):
    """Exactly one of `query` (text) and `similar_to` (one of your asset IDs)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Words to find in images (OCR text) and, with an embedder, what they show",
    )
    similar_to: str | None = Field(
        default=None, min_length=26, max_length=26, description="Find images like this asset"
    )
    limit: int = Field(default=10, ge=1, le=50)
    created_after: AwareDatetime | None = None
    created_before: AwareDatetime | None = None
    max_risk: float | None = Field(
        default=None, ge=0, le=1, description="Only assets whose scan risk score is at most this"
    )


class SearchHitOut(BaseModel):
    asset: AssetOut
    score: float = Field(description="Reciprocal-rank-fusion score: higher is better")
    vector_rank: int | None = Field(description="1-based rank by image similarity, if found")
    keyword_rank: int | None = Field(description="1-based rank by OCR keywords, if found")


class SearchOut(BaseModel):
    items: list[SearchHitOut]
    rankers: list[str] = Field(description="Rankers that ran: vector, keyword")


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    question: str = Field(
        min_length=1, max_length=500, description="A question about what your images say"
    )


class AskOut(BaseModel):
    answer: str = Field(description="Plain text. Never contains links; render it as text only")
    grounded: bool = Field(description="False: nothing in your images answered the question")
    citations: list[str] = Field(description="IDs of your assets the answer is based on")
    sources: int = Field(description="How many of your images were read to answer")
    rankers: list[str] = Field(description="Retrieval rankers that ran: vector, keyword")


# --- web accounts (M10) ----------------------------------------------------------------------

KeyScopeName = Literal["transform", "assets:read", "assets:write", "search", "ask"]


class MagicLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    email: str = Field(max_length=320)


class MagicLinkOut(BaseModel):
    status: Literal["sent"] = "sent"
    message: str = (
        "Check your email: it has a sign-in link, or the next step if you are not invited."
    )


class AuthConfigOut(BaseModel):
    """Public facts the web app needs to word its sign-in and policy pages."""

    signup: Literal["open", "invite"]
    contact_email: str | None


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    token: str = Field(max_length=64)


class DeleteAccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    confirm_email: str = Field(
        max_length=320, description="Your account's email, typed again to confirm the deletion"
    )


class MeOut(BaseModel):
    email: str
    created_at: datetime
    session_expires_at: datetime
    csrf_token: str  # echo as X-CSRF-Token on POST/PUT/PATCH/DELETE; keep in memory only
    scopes: list[KeyScopeName]


class KeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(min_length=1, max_length=40)
    scopes: list[KeyScopeName] = Field(min_length=1, max_length=5)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class KeyOut(BaseModel):
    id: str
    name: str | None
    scopes: list[KeyScopeName]
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None


class KeyListOut(BaseModel):
    items: list[KeyOut]


class CreatedKeyOut(BaseModel):
    key: str  # shown once; only its HMAC is stored
    info: KeyOut


# --- web agent (M12) ----------------------------------------------------------------------------

type RunStatusName = Literal["running", "awaiting_approval", "done", "failed", "expired"]


class AgentRunIn(BaseModel):
    model_config = _STRICT
    task: str = Field(min_length=1, max_length=2000, description="What to do, in plain words")


class DecisionIn(BaseModel):
    model_config = _STRICT
    call_id: str = Field(
        min_length=1, max_length=64, description="`pending.call_id` of the card being answered"
    )


class AgentStepOut(BaseModel):
    tool: str
    outcome: str = Field(description="ok, declined, not_found, not_ready, permission_denied, ...")
    asset_id: str | None


class PendingCallOut(BaseModel):
    call_id: str = Field(description="Quote this to approve or deny; single use")
    tool: str
    arguments: dict[str, Any] = Field(
        description="Validated arguments: exactly what runs on approval. Untrusted: show as text"
    )
    asset_id: str | None
    expires_at: datetime


class AgentOutputOut(BaseModel):
    n: int = Field(ge=1, description="Download with `GET /v1/agent/runs/{id}/outputs/{n}`")
    tool: str
    asset_id: str
    width: int
    height: int


class AgentRunOut(BaseModel):
    id: str
    status: RunStatusName
    stop_reason: str | None = Field(
        description="answered, a budget, loop_detected, approval_expired, server_restarted, ..."
    )
    created_at: datetime
    steps: list[AgentStepOut]
    pending: PendingCallOut | None = Field(description="Set while the run awaits approval")
    answer: str | None = Field(description="Model output, sanitised. Untrusted: show as text")
    citations: list[str]
    outputs: list[AgentOutputOut]


class AgentRunListOut(BaseModel):
    enabled: bool = Field(
        description="False when no language model is configured or the agent is turned off"
    )
    items: list[AgentRunOut] = Field(description="Your runs still held in memory, newest first")
