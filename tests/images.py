"""Image fixtures built in memory, including hostile ones (bombs, disallowed formats, polyglots)."""

from __future__ import annotations

import io
import secrets
import struct
import zlib

from PIL import Image, PngImagePlugin

WHITE = (255, 255, 255)


def encode(img: Image.Image, fmt: str = "PNG", **params: object) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **params)
    return buf.getvalue()


def marker_png(size: tuple[int, int] = (40, 20)) -> bytes:
    """Black RGB image with one white marker pixel at the top-left corner."""
    img = Image.new("RGB", size, (0, 0, 0))
    img.putpixel((0, 0), WHITE)
    return encode(img)


def decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def white_corner(img: Image.Image) -> tuple[int, int]:
    """Location of the (only) bright pixel, as (x, y)."""
    gray = img.convert("L")
    bbox = gray.point(lambda v: 255 if v > 127 else 0).getbbox()
    assert bbox is not None
    return bbox[0], bbox[1]


def png_header_only(width: int, height: int) -> bytes:
    """A PNG whose header claims width x height but carries ~no pixel data (bomb probe)."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload)
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 16)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def disallowed_formats() -> dict[str, bytes]:
    """Real files in formats Pillow can decode but SightGuard must refuse, plus text formats."""
    img = Image.new("RGB", (8, 8), (10, 20, 30))
    return {
        "gif": encode(img, "GIF"),
        "bmp": encode(img, "BMP"),
        "tiff": encode(img, "TIFF"),
        "ico": encode(img, "ICO"),
        "ppm": encode(img, "PPM"),
        "svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        "pdf": b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF",
        "empty": b"",
    }


def unique_png() -> bytes:
    """A marker PNG whose bytes differ on every call (uploads dedupe on identical bytes)."""
    img = Image.new("RGB", (40, 20), (0, 0, 0))
    img.putpixel((0, 0), WHITE)
    img.putpixel((39, 19), tuple(secrets.token_bytes(3)))
    img.putpixel((38, 19), tuple(secrets.token_bytes(3)))
    return encode(img)


def text_png(colour: tuple[int, int, int], text: str = "") -> bytes:
    """A unique PNG of one colour whose tEXt chunk stands in for OCR text (``preparers.clean``)."""
    img = Image.new("RGB", (40, 20), colour)
    img.putpixel((39, 19), tuple(secrets.token_bytes(3)))  # unique bytes, same mean colour
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text("ocr", text)
    return encode(img, pnginfo=info)
