"""Characterization tests: pin the original server's behaviour before refactoring (M0)."""

from __future__ import annotations

import pytest

from sightguard.legacy import image_processor_pb2 as pb
from sightguard.legacy.image_processor_pb2_grpc import ImageProcessorStub
from tests.conftest import decode, make_png

WHITE = (255, 255, 255)


def process(stub: ImageProcessorStub, **kwargs: object) -> pb.ImageResponse:
    kwargs.setdefault("image_data", make_png())
    response: pb.ImageResponse = stub.ProcessImage(pb.ImageRequest(**kwargs))  # type: ignore[arg-type]
    return response


def test_no_ops_returns_png_copy(stub: ImageProcessorStub) -> None:
    resp = process(stub)
    assert resp.message == "Success"
    out = decode(resp.processed_image)
    assert (out.format, out.size) == ("PNG", (40, 20))
    assert len(resp.intermediate_images) == 0
    assert resp.thumbnail_image == b""


def test_flip_horizontal_moves_marker_to_top_right(stub: ImageProcessorStub) -> None:
    out = decode(process(stub, operations=["flip_horizontal"]).processed_image)
    assert out.getpixel((39, 0)) == WHITE


def test_flip_vertical_moves_marker_to_bottom_left(stub: ImageProcessorStub) -> None:
    out = decode(process(stub, operations=["flip_vertical"]).processed_image)
    assert out.getpixel((0, 19)) == WHITE


def test_rotate_positive_degrees_is_counter_clockwise_with_expand(stub: ImageProcessorStub) -> None:
    out = decode(process(stub, operations=["rotate"], rotate_degrees=90).processed_image)
    assert out.size == (20, 40)
    assert out.getpixel((0, 39)) == WHITE  # top-left -> bottom-left == counter-clockwise


def test_grayscale_produces_single_channel(stub: ImageProcessorStub) -> None:
    out = decode(process(stub, operations=["grayscale"]).processed_image)
    assert out.mode == "L"


def test_resize_to_exact_dimensions(stub: ImageProcessorStub) -> None:
    out = decode(
        process(stub, operations=["resize"], resize_width=10, resize_height=7).processed_image
    )
    assert out.size == (10, 7)


@pytest.mark.parametrize(("w", "h"), [(0, 10), (-5, 10), (10, 0)])
def test_resize_with_non_positive_dimension_is_silently_ignored(
    stub: ImageProcessorStub, w: int, h: int
) -> None:
    resp = process(stub, operations=["resize"], resize_width=w, resize_height=h)
    assert resp.message == "Success"
    assert decode(resp.processed_image).size == (40, 20)


def test_thumbnail_defaults_to_30px_and_keeps_aspect(stub: ImageProcessorStub) -> None:
    thumb = decode(process(stub, generate_thumbnail=True).thumbnail_image)
    assert thumb.size == (30, 15)


def test_thumbnail_custom_size(stub: ImageProcessorStub) -> None:
    resp = process(stub, generate_thumbnail=True, thumbnail_width=8, thumbnail_height=8)
    assert decode(resp.thumbnail_image).size == (8, 4)


def test_ops_apply_in_order_and_return_each_intermediate(stub: ImageProcessorStub) -> None:
    resp = process(
        stub,
        operations=["resize", "rotate", "grayscale"],
        resize_width=10,
        resize_height=4,
        rotate_degrees=90,
    )
    out = decode(resp.processed_image)
    assert (out.size, out.mode) == ((4, 10), "L")
    assert [decode(i).size for i in resp.intermediate_images] == [(10, 4), (4, 10), (4, 10)]


def test_jpeg_input_accepted(stub: ImageProcessorStub) -> None:
    resp = process(stub, image_data=make_png(fmt="JPEG"))
    assert resp.message == "Success"


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_invalid_image_reports_error_in_band(stub: ImageProcessorStub, data: bytes) -> None:
    resp = process(stub, image_data=data)
    assert resp.message.startswith("Error processing image on server side:")
    assert resp.processed_image == b""


def test_unknown_operation_is_silently_ignored(stub: ImageProcessorStub) -> None:
    """Audit B5: pinned as current behaviour; M1 rejects unknown ops with INVALID_ARGUMENT."""
    resp = process(stub, operations=["rm -rf /"])
    assert resp.message == "Success"
    assert len(resp.intermediate_images) == 1


@pytest.mark.xfail(reason="Audit B4: CMYK input cannot be written as PNG; fixed in M1")
def test_cmyk_jpeg_is_processed(stub: ImageProcessorStub) -> None:
    resp = process(stub, image_data=make_png(mode="CMYK", fmt="JPEG"))
    assert resp.message == "Success"
