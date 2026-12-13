"""A small, hardened REST client for SightGuard's own API (CLI, agent tools, MCP server).

Every request carries the caller's API key, so the client is strict about where it may go:

* plain ``http`` only to a loopback host (the key would otherwise travel in clear),
* environment proxies ignored and redirects refused (``netutil.build_opener``),
* TLS verified, optionally against a private CA,
* every reply read with a size cap, so a hostile or broken server cannot exhaust memory.

Failures become one ``ApiError`` with a stable ``code``: the server's error code when it sent
one, otherwise ``http_error``, ``unreachable``, ``bad_reply`` or ``reply_too_large``. Messages
from the server are sanitised before anyone prints them.
"""

from __future__ import annotations

import json
import secrets
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Final
from urllib.parse import urlencode, urlsplit

from sightguard.netutil import build_opener, is_loopback
from sightguard.rag.answer import sanitize
from sightguard.telemetry.tracing import inject_headers

DEFAULT_TIMEOUT_SECONDS: Final = 60.0
DEFAULT_URL: Final = "http://127.0.0.1:8000"  # the API on this machine (SIGHTGUARD_URL)
JSON_REPLY_LIMIT: Final = 1024 * 1024  # search pages, asset records, answers: far smaller
ERROR_REPLY_LIMIT: Final = 64 * 1024


class ApiError(Exception):
    """A failed API call. ``code`` is machine-readable; ``str(err)`` is safe to print."""

    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.message}" if self.status is not None else self.message


def api_base(url: str) -> str:
    """Validate an API base URL and strip its trailing slash.

    Raises ``ValueError`` (with a message for the user) for anything but an http(s) URL with a
    host, and for plain http to a non-loopback host.
    """
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"--url must be an http(s) URL, got {url!r}")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("--url must not carry credentials, a query or a fragment")
    if parts.scheme == "http" and not is_loopback(parts.hostname):
        raise ValueError("--url must use https unless the host is loopback")
    return url.rstrip("/")


def _error_from(raw: bytes, status: int) -> ApiError:
    """The server's ``{"error": {"code", "message"}}``, or a bare HTTP status."""
    try:
        error = json.loads(raw)["error"]
        code, message = error["code"], error["message"]
    except UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError:
        return ApiError("http_error", f"HTTP {status}")
    if not isinstance(code, str) or not isinstance(message, str):
        return ApiError("http_error", f"HTTP {status}")
    return ApiError(sanitize(code)[:64], sanitize(message)[:300], status)


class ApiClient:
    """Synchronous JSON/bytes client bound to one base URL and one API key."""

    def __init__(
        self,
        base_url: str,
        key: str,
        *,
        ca_cert: Path | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._base = api_base(base_url)
        self._key = key
        self._timeout = timeout
        tls = ssl.create_default_context(cafile=str(ca_cert)) if ca_cert else None
        self._opener = build_opener(tls)

    @property
    def base_url(self) -> str:
        return self._base

    def get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, object]:
        query = f"?{urlencode(params)}" if params else ""
        return self._json(self._send("GET", path + query, None, {}, JSON_REPLY_LIMIT))

    def post_json(self, path: str, body: dict[str, object]) -> dict[str, object]:
        data = json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        return self._json(self._send("POST", path, data, headers, JSON_REPLY_LIMIT))

    def get_bytes(self, path: str, max_bytes: int) -> bytes:
        return self._send("GET", path, None, {}, max_bytes)

    def post_multipart(
        self, path: str, fields: dict[str, str], file_field: str, file: bytes, max_reply: int
    ) -> dict[str, object]:
        """``multipart/form-data`` with text ``fields`` and one file (sent as ``upload.png``)."""
        boundary = secrets.token_hex(16)
        parts: list[bytes] = []
        for name, value in fields.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
                + value.encode()
                + b"\r\n"
            )
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            'filename="upload.png"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + file
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        return self._json(self._send("POST", path, b"".join(parts), headers, max_reply))

    def _send(
        self, method: str, path: str, data: bytes | None, headers: dict[str, str], limit: int
    ) -> bytes:
        url = self._base + path
        request = urllib.request.Request(  # noqa: S310  (scheme checked in api_base)
            url,
            data=data,
            # W3C trace headers only (never baggage): the server links its trace to ours.
            headers={"Authorization": f"Bearer {self._key}", **inject_headers(), **headers},
            method=method,
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                raw: bytes = response.read(limit + 1)
        except urllib.error.HTTPError as err:  # 4xx/5xx and refused redirects
            with err:
                raise _error_from(err.read(ERROR_REPLY_LIMIT), err.code) from err
        except (OSError, ValueError) as err:  # refused, timed out, TLS failure
            raise ApiError("unreachable", f"cannot reach {url}: {err}") from err
        if len(raw) > limit:
            raise ApiError("reply_too_large", "the server sent a reply that is too large")
        return raw

    @staticmethod
    def _json(raw: bytes) -> dict[str, object]:
        try:
            reply = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise ApiError("bad_reply", "the server sent a malformed reply") from err
        if not isinstance(reply, dict):
            raise ApiError("bad_reply", "the server sent a malformed reply")
        return reply
