"""The calls the tools need, behind a small port so the agent can be tested without HTTP.

``RestImageApi`` is an API client holding its own key (CLI agent, MCP server). The web agent
uses ``sightguard.agent.service_api.ServiceImageApi``, which calls the same services in-process
as the signed-in user. Either way the service stays the single authorisation chokepoint; nothing
here decides who may see what.
"""

from __future__ import annotations

import base64
import binascii
import json
import struct
from dataclasses import dataclass
from typing import Any, Final, Protocol

from sightguard.client import ApiClient, ApiError

PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
MAX_CONTENT_BYTES: Final = 32 * 1024 * 1024  # a stored PNG; the API's own upload cap is 10 MiB
MAX_TRANSFORM_REPLY_BYTES: Final = 64 * 1024 * 1024  # base64 image + thumbnail


@dataclass(frozen=True, slots=True)
class Png:
    data: bytes
    width: int
    height: int


class ImageApi(Protocol):
    """What the tools may do. Every method raises ``ApiError`` on failure."""

    def search(self, query: str, limit: int) -> dict[str, object]: ...

    def asset(self, asset_id: str) -> dict[str, object]: ...

    def scan_report(self, asset_id: str) -> dict[str, object]: ...

    def ask(self, question: str) -> dict[str, object]: ...

    def transform(self, asset_id: str, spec: dict[str, Any]) -> tuple[Png, Png | None]:
        """Download a ready asset and transform it; the image and the thumbnail, if asked."""
        ...


def png_from_bytes(data: bytes) -> Png:
    """A PNG checked by magic bytes; its size read from the IHDR chunk."""
    # Signature (8) + IHDR length (4) + "IHDR" (4) + width (4) + height (4).
    if not data.startswith(PNG_MAGIC) or len(data) < 24 or data[12:16] != b"IHDR":
        raise ApiError("bad_reply", "the server sent a malformed reply")
    width, height = struct.unpack(">II", data[16:24])
    return Png(data, width, height)


def _png(value: object) -> Png:
    """A base64 PNG from a reply."""
    if not isinstance(value, str):
        raise ApiError("bad_reply", "the server sent a malformed reply")
    try:
        data = base64.b64decode(value, validate=True)
    except binascii.Error as err:
        raise ApiError("bad_reply", "the server sent a malformed reply") from err
    return png_from_bytes(data)


class RestImageApi:
    """``ImageApi`` over the SightGuard REST API. Asset IDs are validated by the tools before
    they reach a URL path, so no caller-controlled text is ever spliced into one unchecked."""

    def __init__(self, client: ApiClient) -> None:
        self._client = client

    def search(self, query: str, limit: int) -> dict[str, object]:
        return self._client.post_json("/v1/search", {"query": query, "limit": limit})

    def asset(self, asset_id: str) -> dict[str, object]:
        return self._client.get_json(f"/v1/assets/{asset_id}")

    def scan_report(self, asset_id: str) -> dict[str, object]:
        return self._client.get_json(f"/v1/assets/{asset_id}/scan")

    def ask(self, question: str) -> dict[str, object]:
        return self._client.post_json("/v1/ask", {"question": question})

    def transform(self, asset_id: str, spec: dict[str, Any]) -> tuple[Png, Png | None]:
        source = self._client.get_bytes(f"/v1/assets/{asset_id}/content", MAX_CONTENT_BYTES)
        reply = self._client.post_multipart(
            "/v1/transform",
            {"spec": json.dumps(spec, separators=(",", ":"))},
            "image",
            source,
            MAX_TRANSFORM_REPLY_BYTES,
        )
        thumbnail = reply.get("thumbnail")
        return _png(reply.get("image")), None if thumbnail is None else _png(thumbnail)
