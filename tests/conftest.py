from __future__ import annotations

import io
from collections.abc import Iterator

import grpc
import pytest
from PIL import Image

from sightguard.legacy import image_processor_pb2_grpc
from sightguard.legacy.server import create_server


def make_png(size: tuple[int, int] = (40, 20), mode: str = "RGB", fmt: str = "PNG") -> bytes:
    """Black image with a single white marker pixel at the top-left corner."""
    color: int | tuple[int, ...] = 0 if mode in {"L", "CMYK"} else (0, 0, 0)
    if mode == "CMYK":
        color = (0, 0, 0, 255)
    img = Image.new(mode, size, color)
    img.putpixel((0, 0), (255, 255, 255) if mode == "RGB" else 255 if mode == "L" else (0, 0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


@pytest.fixture(scope="session")
def server_target() -> Iterator[str]:
    server, port = create_server("127.0.0.1:0")
    server.start()
    yield f"127.0.0.1:{port}"
    server.stop(grace=None)


@pytest.fixture
def stub(server_target: str) -> Iterator[image_processor_pb2_grpc.ImageProcessorStub]:
    with grpc.insecure_channel(server_target) as channel:
        yield image_processor_pb2_grpc.ImageProcessorStub(channel)
