"""Pure image pipeline: format gate -> header limits -> simulated op chain -> execute -> re-encode.

Runs inside the sandbox child in production, and in-process in tests. Every check that can be done
on sizes alone happens before any pixel work, so hostile requests are rejected cheaply.
"""

from __future__ import annotations

import io
import math
import struct
import warnings
import zlib
from datetime import datetime

from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging.model import (
    Axis,
    DecodedUpload,
    Flip,
    Grayscale,
    Limits,
    Normalized,
    Op,
    Resize,
    Rotate,
    Thumbnail,
    TransformResult,
    TransformSpec,
)

_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"\xff\xd8\xff", "JPEG"),
)
_EXIF_TIME_FORMAT = "%Y:%m:%d %H:%M:%S"
_EXIF_TIME_LENGTH = 19  # exactly "YYYY:MM:DD HH:MM:SS"; anything longer is not trusted
# Text-bearing metadata read for the injection scanner only (F3.3), then dropped with the rest.
_TEXT_TAGS = (
    ExifTags.Base.ImageDescription,
    ExifTags.Base.Make,
    ExifTags.Base.Model,
    ExifTags.Base.Software,
    ExifTags.Base.Artist,
    ExifTags.Base.Copyright,
)
_XP_TAGS = (0x9C9B, 0x9C9C, 0x9C9D, 0x9C9E, 0x9C9F)  # Windows XPTitle..XPSubject, UTF-16LE
_INFO_BYTES_KEYS = ("comment", "xmp")  # JPEG COM segment, XMP packet
_UNICODE_PREFIX = b"UNICODE\0"  # EXIF UserComment charset codes are 8 bytes
# Modes PNG can store as-is; anything else is converted before encoding (fixes B4: CMYK).
_PNG_MODES = frozenset({"1", "L", "LA", "I", "I;16", "RGB", "RGBA"})
# Errors Pillow raises for malformed input. Anything else is a bug and surfaces as INTERNAL.
_DECODE_ERRORS = (
    UnidentifiedImageError,
    OSError,
    SyntaxError,
    ValueError,
    EOFError,
    struct.error,
    zlib.error,
    Image.DecompressionBombError,
)


def sniff_format(data: bytes) -> str:
    """Decide the format from magic bytes only; filenames and Content-Type are ignored."""
    for magic, fmt in _MAGIC:
        if data.startswith(magic):
            return fmt
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    raise SightGuardError(ErrorCode.UNSUPPORTED_FORMAT, "only JPEG, PNG and WebP are accepted")


def _check_size(size: tuple[int, int], limits: Limits, what: str, code: ErrorCode) -> None:
    w, h = size
    if w > limits.max_side or h > limits.max_side or w * h > limits.max_pixels:
        raise SightGuardError(
            code,
            f"{what} would be {w}x{h}; limit is {limits.max_side}px per side "
            f"and {limits.max_pixels} pixels",
        )


def _rotated_bound(size: tuple[int, int], degrees_cw: int) -> tuple[int, int]:
    """Upper bound of Pillow's expanded canvas; exact for multiples of 90 degrees."""
    w, h = size
    if degrees_cw % 180 == 0:
        return w, h
    if degrees_cw % 90 == 0:
        return h, w
    rad = math.radians(degrees_cw)
    cos, sin = abs(math.cos(rad)), abs(math.sin(rad))
    return math.ceil(w * cos + h * sin) + 1, math.ceil(w * sin + h * cos) + 1


def _validate_op(op: Op, limits: Limits) -> None:
    match op:
        case Rotate(degrees_cw=deg) if abs(deg) > limits.max_rotate_degrees:
            raise SightGuardError(
                ErrorCode.INVALID_REQUEST,
                f"rotate degrees must be within +/-{limits.max_rotate_degrees}",
            )
        case Resize(width=w, height=h) if w < 1 or h < 1:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "resize width and height must be >= 1")
        case _:
            pass


def _validate_thumbnail(thumb: Thumbnail, limits: Limits) -> None:
    if thumb.max_width < 1 or thumb.max_height < 1:
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "thumbnail size must be >= 1")
    _check_size((thumb.max_width, thumb.max_height), limits, "thumbnail", ErrorCode.LIMIT_EXCEEDED)


def simulate(size: tuple[int, int], spec: TransformSpec, limits: Limits) -> tuple[int, int]:
    """Compute every intermediate size of the op chain without touching pixels (SR-05).

    Raises LIMIT_EXCEEDED if any step would exceed the limits (transform bombs, audit S1-S3).
    """
    if len(spec.ops) > limits.max_ops:
        raise SightGuardError(ErrorCode.LIMIT_EXCEEDED, f"at most {limits.max_ops} ops per request")
    if spec.thumbnail is not None:
        _validate_thumbnail(spec.thumbnail, limits)
    for op in spec.ops:
        _validate_op(op, limits)
        match op:
            case Rotate(degrees_cw=deg):
                size = _rotated_bound(size, deg)
            case Resize(width=w, height=h):
                size = (w, h)
            case Flip() | Grayscale():
                pass
        _check_size(size, limits, "output", ErrorCode.LIMIT_EXCEEDED)
    return size


def _apply(img: Image.Image, op: Op) -> Image.Image:
    match op:
        case Flip(axis=axis):
            return ImageOps.mirror(img) if axis is Axis.HORIZONTAL else ImageOps.flip(img)
        case Rotate(degrees_cw=deg):
            # Pillow rotates counter-clockwise for positive angles (audit B1).
            return img.rotate(-deg, expand=True)
        case Grayscale():
            return ImageOps.grayscale(img)
        case Resize(width=w, height=h):
            return img.resize((w, h))


def _normalise_mode(img: Image.Image) -> Image.Image:
    if img.mode in _PNG_MODES:
        return img
    has_alpha = img.mode in {"PA", "RGBa", "La"} or "transparency" in img.info
    return img.convert("RGBA" if has_alpha else "RGB")


def _encode_png(img: Image.Image) -> bytes:
    """Re-encode with no metadata: EXIF, ICC, text chunks and any trailing bytes are dropped."""
    img.info = {}
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _capture_time(exif: Image.Exif) -> datetime | None:
    """EXIF DateTimeOriginal if exactly well formed, else None (AB11: never trust raw text)."""
    value = exif.get_ifd(ExifTags.IFD.Exif).get(ExifTags.Base.DateTimeOriginal)
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not isinstance(value, str):
        return None
    value = value.rstrip("\x00")
    if len(value) != _EXIF_TIME_LENGTH:
        return None
    try:
        return datetime.strptime(value, _EXIF_TIME_FORMAT)  # EXIF has no time zone
    except ValueError:
        return None


def _as_text(value: object, encoding: str = "utf-8") -> str:
    if isinstance(value, bytes):
        value = value.decode(encoding, errors="replace")
    return value.replace("\x00", " ").strip() if isinstance(value, str) else ""


def _user_comment(value: object) -> str:
    if not isinstance(value, bytes):
        return _as_text(value)
    if value.startswith(_UNICODE_PREFIX):
        return _as_text(value[8:], "utf-16")
    return _as_text(value[8:])  # ASCII / undefined charset; JIS is read as best effort


def _metadata_text(img: Image.Image, exif: Image.Exif) -> tuple[str, ...]:
    """Every distinct text-bearing metadata value, for scanning only (never stored).

    Not cut here: text dropped silently is text an attacker can use. The upload size and Pillow's
    own text limits bound it, and the scanner reports what is past its budget.
    """
    values = [_as_text(exif.get(tag)) for tag in _TEXT_TAGS]
    values += [_as_text(exif.get(tag), "utf-16-le") for tag in _XP_TAGS]
    values.append(_user_comment(exif.get_ifd(ExifTags.IFD.Exif).get(ExifTags.Base.UserComment)))
    values += [_as_text(img.info.get(key)) for key in _INFO_BYTES_KEYS]
    values += [_as_text(v) for v in img.info.values() if isinstance(v, str)]  # PNG text chunks
    return tuple(dict.fromkeys(v for v in values if v))  # dedupe, keep order


def decode_upload(data: bytes, limits: Limits) -> DecodedUpload:
    """Decode the first frame within limits, with the capture time and metadata text."""
    if len(data) > limits.max_bytes:
        raise SightGuardError(
            ErrorCode.PAYLOAD_TOO_LARGE, f"image exceeds {limits.max_bytes} bytes"
        )
    if not data:
        raise SightGuardError(ErrorCode.UNSUPPORTED_FORMAT, "empty upload")
    fmt = sniff_format(data)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            opened = Image.open(io.BytesIO(data), formats=[fmt])
            # The header gives the size before any pixel buffer exists (SR-04).
            _check_size(opened.size, limits, "input", ErrorCode.PAYLOAD_TOO_LARGE)
            opened.load()  # first frame only: animations are flattened to one still image
            exif = opened.getexif()
            captured_at = _capture_time(exif)
            metadata_text = _metadata_text(opened, exif)
            img = ImageOps.exif_transpose(opened)  # B8: honour camera orientation
    except Image.DecompressionBombError as exc:
        raise SightGuardError(ErrorCode.PAYLOAD_TOO_LARGE, "image has too many pixels") from exc
    except Image.DecompressionBombWarning as exc:
        raise SightGuardError(ErrorCode.PAYLOAD_TOO_LARGE, "image has too many pixels") from exc
    except _DECODE_ERRORS as exc:
        raise SightGuardError(ErrorCode.CORRUPT_IMAGE, f"could not decode {fmt} image") from exc
    return DecodedUpload(_normalise_mode(img), captured_at, metadata_text)


def normalize_decoded(upload: DecodedUpload) -> Normalized:
    """Re-encode a decoded upload for storage, keeping only the allowlisted metadata.

    Clears ``upload.image.info`` (as every encode here does); the pixels are untouched.
    """
    img = upload.image
    return Normalized(_encode_png(img), img.width, img.height, upload.captured_at)


def normalize(data: bytes, limits: Limits) -> Normalized:
    """Prepare an upload for storage: decode, orient, drop all metadata but the allowlist."""
    return normalize_decoded(decode_upload(data, limits))


def transform(data: bytes, spec: TransformSpec, limits: Limits) -> TransformResult:
    img = decode_upload(data, limits).image
    bound = simulate(img.size, spec, limits)

    for op in spec.ops:
        img = _normalise_mode(_apply(img, op))
    if img.width > bound[0] or img.height > bound[1]:  # defence in depth: never trust simulation
        raise SightGuardError(ErrorCode.INTERNAL, "output exceeded its simulated bound")

    image = _encode_png(img)
    _check_output(len(image), limits)
    thumbnail = None
    if spec.thumbnail is not None:
        thumb = img.copy()
        thumb.thumbnail((spec.thumbnail.max_width, spec.thumbnail.max_height))
        thumbnail = _encode_png(thumb)
        _check_output(len(image) + len(thumbnail), limits)
    return TransformResult(image, thumbnail, img.width, img.height)


def _check_output(size: int, limits: Limits) -> None:
    if size > limits.max_output_bytes:
        raise SightGuardError(
            ErrorCode.LIMIT_EXCEEDED,
            f"output exceeds {limits.max_output_bytes} bytes: use a smaller size or a thumbnail",
        )
