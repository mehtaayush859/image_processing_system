"""Pure imaging core: correctness of each op, fixes for bugs B1-B8, and size limits."""

from __future__ import annotations

import io
from os import urandom as random_bytes

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.evals.images import encode
from sightguard.imaging import (
    Axis,
    Flip,
    Grayscale,
    Limits,
    Op,
    Resize,
    Rotate,
    Thumbnail,
    TransformSpec,
    simulate,
    sniff_format,
    transform,
)
from tests.images import decode, disallowed_formats, marker_png, png_header_only, white_corner

LIMITS = Limits()


def run(data: bytes, *ops: Op, thumbnail: Thumbnail | None = None) -> Image.Image:
    return decode(transform(data, TransformSpec(ops=ops, thumbnail=thumbnail), LIMITS).image)


def error_code(data: bytes, *ops: Op, limits: Limits = LIMITS) -> ErrorCode:
    with pytest.raises(SightGuardError) as exc:
        transform(data, TransformSpec(ops=ops), limits)
    return exc.value.code


# --- Op correctness -------------------------------------------------------------------------


def test_no_ops_round_trips_as_png() -> None:
    result = transform(marker_png(), TransformSpec(), LIMITS)
    assert result.image.startswith(b"\x89PNG")
    assert (result.width, result.height) == (40, 20)
    assert result.thumbnail is None


def test_flip_horizontal_moves_marker_right() -> None:
    assert white_corner(run(marker_png(), Flip(Axis.HORIZONTAL))) == (39, 0)


def test_flip_vertical_moves_marker_down() -> None:
    assert white_corner(run(marker_png(), Flip(Axis.VERTICAL))) == (0, 19)


def test_rotate_positive_is_clockwise() -> None:
    """B1: +90 must turn the image right; top-left marker ends at top-right."""
    img = run(marker_png(), Rotate(90))
    assert img.size == (20, 40)
    assert white_corner(img) == (19, 0)


def test_each_rotate_keeps_its_own_angle() -> None:
    """B2: per-op parameters; 90 then -90 is the identity."""
    img = run(marker_png(), Rotate(90), Rotate(-90))
    assert img.size == (40, 20)
    assert white_corner(img) == (0, 0)


def test_grayscale_and_resize() -> None:
    img = run(marker_png(), Grayscale(), Resize(10, 5))
    assert (img.mode, img.size) == ("L", (10, 5))


def test_cmyk_jpeg_is_processed() -> None:
    """B4: CMYK input is converted instead of failing at PNG encode."""
    data = encode(Image.new("CMYK", (16, 16), (0, 0, 0, 0)), "JPEG")
    assert run(data, Flip(Axis.HORIZONTAL)).mode == "RGB"


@pytest.mark.parametrize("mode", ["1", "L", "LA", "P", "RGBA", "I;16"])
def test_png_modes_survive_every_op(mode: str) -> None:
    data = encode(Image.new(mode, (12, 8)))
    ops: tuple[Op, ...] = (Flip(Axis.VERTICAL), Rotate(45), Resize(6, 6), Grayscale())
    assert run(data, *ops).size == (6, 6)


def test_webp_input_is_accepted() -> None:
    assert run(encode(Image.new("RGB", (8, 8)), "WEBP")).size == (8, 8)


def test_thumbnail_default_size_is_256() -> None:
    """B6: one default, everywhere."""
    assert Thumbnail() == Thumbnail(256, 256)
    result = transform(marker_png((1024, 512)), TransformSpec(thumbnail=Thumbnail()), LIMITS)
    assert result.thumbnail is not None
    assert decode(result.thumbnail).size == (256, 128)


def test_thumbnail_never_upscales() -> None:
    result = transform(marker_png((40, 20)), TransformSpec(thumbnail=Thumbnail(400, 400)), LIMITS)
    assert result.thumbnail is not None
    assert decode(result.thumbnail).size == (40, 20)


def test_exif_orientation_is_applied() -> None:
    """B8: a phone photo tagged 'rotate 90 CW' (orientation 6) comes out upright."""
    img = Image.new("RGB", (40, 20))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = run(encode(img, "JPEG", exif=exif.tobytes()))
    assert out.size == (20, 40)


def test_metadata_is_stripped() -> None:
    """SR-07: EXIF (e.g. GPS) and ICC profiles never reach the output."""
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    data = encode(Image.new("RGB", (8, 8)), "JPEG", exif=exif.tobytes(), icc_profile=b"icc" * 50)
    out = decode(transform(data, TransformSpec(), LIMITS).image)
    assert "exif" not in out.info
    assert "icc_profile" not in out.info
    assert b"SecretCam" not in transform(data, TransformSpec(), LIMITS).image


# --- Format gate (AB3, AB4) ---------------------------------------------------------------


@pytest.mark.parametrize(("name", "data"), disallowed_formats().items())
def test_disallowed_formats_are_refused(name: str, data: bytes) -> None:
    assert error_code(data) is ErrorCode.UNSUPPORTED_FORMAT, name


@pytest.mark.parametrize(
    ("data", "fmt"),
    [
        (encode(Image.new("RGB", (2, 2)), "PNG"), "PNG"),
        (encode(Image.new("RGB", (2, 2)), "JPEG"), "JPEG"),
        (encode(Image.new("RGB", (2, 2)), "WEBP"), "WEBP"),
    ],
)
def test_sniff_format_uses_magic_bytes(data: bytes, fmt: str) -> None:
    assert sniff_format(data) == fmt


def test_polyglot_trailing_payload_is_dropped() -> None:
    payload = b"<html><script>alert(document.cookie)</script></html>"
    out = transform(marker_png() + payload, TransformSpec(), LIMITS).image
    assert payload not in out


def test_magic_says_png_but_body_is_not() -> None:
    assert error_code(b"\x89PNG\r\n\x1a\n" + b"not really a png" * 4) is ErrorCode.CORRUPT_IMAGE


@settings(max_examples=150, deadline=None)
@given(junk=st.binary(max_size=256), magic=st.sampled_from([b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"]))
def test_garbage_after_magic_is_a_clean_error(junk: bytes, magic: bytes) -> None:
    """Fuzz: malformed files must map to a stable error code, never an internal crash."""
    with pytest.raises(SightGuardError) as exc:
        transform(magic + junk, TransformSpec(), LIMITS)
    assert exc.value.code in {ErrorCode.CORRUPT_IMAGE, ErrorCode.PAYLOAD_TOO_LARGE}


def test_truncated_png_is_corrupt() -> None:
    data = encode(Image.effect_noise((64, 64), 50))
    assert error_code(data[: len(data) // 2]) is ErrorCode.CORRUPT_IMAGE


# --- Limits (AB1, AB2) ----------------------------------------------------------------------


def test_too_many_bytes() -> None:
    assert error_code(marker_png(), limits=Limits(max_bytes=10)) is ErrorCode.PAYLOAD_TOO_LARGE


@pytest.mark.parametrize("dims", [(50_000, 50_000), (6000, 5000), (9000, 10)])
def test_decompression_bomb_rejected_from_header(dims: tuple[int, int]) -> None:
    """AB2: rejected from the header alone, before any pixel buffer is allocated."""
    assert error_code(png_header_only(*dims)) is ErrorCode.PAYLOAD_TOO_LARGE


def test_transform_bomb_rejected_before_execution() -> None:
    """AB1 / audit S1: 1x1 PNG -> 30000x30000 took 6 s and 2.7 GB before the fix."""
    tiny = encode(Image.new("RGB", (1, 1)))
    assert error_code(tiny, Resize(30_000, 30_000)) is ErrorCode.LIMIT_EXCEEDED


def test_rotate_amplification_rejected() -> None:
    """Audit S2: a 45 degree rotate grows the canvas past the side limit."""
    limits = Limits(max_side=100)
    assert simulate((100, 100), TransformSpec(ops=(Rotate(0),)), limits) == (100, 100)
    with pytest.raises(SightGuardError) as exc:
        simulate((100, 100), TransformSpec(ops=(Rotate(45),)), limits)
    assert exc.value.code is ErrorCode.LIMIT_EXCEEDED


def test_op_count_limit() -> None:
    """Audit S3."""
    ops = tuple(Flip(Axis.HORIZONTAL) for _ in range(LIMITS.max_ops + 1))
    assert error_code(marker_png(), *ops) is ErrorCode.LIMIT_EXCEEDED


@pytest.mark.parametrize(
    "op",
    [Resize(0, 5), Resize(5, 0), Rotate(361), Rotate(-361), Resize(9000, 1)],
)
def test_out_of_range_parameters(op: Op) -> None:
    assert error_code(marker_png(), op) in {ErrorCode.INVALID_REQUEST, ErrorCode.LIMIT_EXCEEDED}


@pytest.mark.parametrize("thumb", [Thumbnail(0, 10), Thumbnail(10, 9000)])
def test_out_of_range_thumbnail(thumb: Thumbnail) -> None:
    with pytest.raises(SightGuardError):
        transform(marker_png(), TransformSpec(thumbnail=thumb), LIMITS)


op_strategy = st.one_of(
    st.builds(Flip, st.sampled_from(Axis)),
    st.builds(Rotate, st.integers(-360, 360)),
    st.just(Grayscale()),
    st.builds(Resize, st.integers(1, 64), st.integers(1, 64)),
)


@settings(max_examples=60, deadline=None)
@given(
    size=st.tuples(st.integers(1, 48), st.integers(1, 48)),
    ops=st.lists(op_strategy, max_size=5),
)
def test_simulation_bounds_real_output(size: tuple[int, int], ops: list[Op]) -> None:
    """Property: the simulated size is never smaller than what Pillow really produces,
    so a chain that passes simulation can never exceed the limits during execution."""
    spec = TransformSpec(ops=tuple(ops))
    predicted = simulate(size, spec, LIMITS)
    result = transform(encode(Image.new("RGB", size)), spec, LIMITS)
    assert result.width <= predicted[0]
    assert result.height <= predicted[1]


def test_output_is_png_even_for_jpeg_input() -> None:
    out = transform(encode(Image.new("RGB", (4, 4)), "JPEG"), TransformSpec(), LIMITS).image
    assert Image.open(io.BytesIO(out)).format == "PNG"


def _noise_png(side: int) -> bytes:
    """Random pixels: PNG cannot compress them, so the output is about side * side * 3 bytes."""
    return encode(Image.frombytes("RGB", (side, side), random_bytes(side * side * 3)))


def test_a_large_output_is_refused() -> None:
    """R7: a small upload resized up must not become a huge response (82 MB of JSON before)."""
    limits = Limits(max_output_bytes=100_000)
    with pytest.raises(SightGuardError) as exc:
        transform(_noise_png(100), TransformSpec(ops=(Resize(400, 400),)), limits)
    assert exc.value.code is ErrorCode.LIMIT_EXCEEDED
    assert "output" in exc.value.message


def test_the_thumbnail_counts_towards_the_output_cap() -> None:
    data = _noise_png(150)  # about 67 KB of output, plus a thumbnail of the same size
    spec = TransformSpec(ops=(), thumbnail=Thumbnail(150, 150))
    assert transform(data, TransformSpec(ops=()), Limits(max_output_bytes=100_000)).width == 150
    with pytest.raises(SightGuardError):
        transform(data, spec, Limits(max_output_bytes=100_000))
