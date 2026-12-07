"""Blob storage for normalised image bytes, addressed by server-generated ULID keys.

User-supplied names never reach the filesystem: a key must match the ULID pattern before it is
turned into a path, so traversal (``../``), absolute paths and odd characters are impossible.
Writes go to a private temp file and are renamed into place, so readers never see half a file.
"""

from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid
from sightguard.logs import log_event


class BlobStore(Protocol):
    """Port for image bytes; an S3-compatible store can replace the local one later."""

    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


def _unavailable(op: str, exc: OSError) -> SightGuardError:
    log_event("blob_error", logging.ERROR, op=op, errno=exc.errno)
    return SightGuardError(ErrorCode.UNAVAILABLE, "storage unavailable")


class LocalBlobStore:
    """Files under ``root/<last 2 chars>/<key>`` (the random tail spreads keys evenly)."""

    def __init__(self, root: Path) -> None:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        if not is_ulid(key):
            raise ValueError("blob keys must be ULIDs")
        return self.root / key[-2:] / key

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        try:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # created with mode 0600
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
            finally:
                Path(tmp).unlink(missing_ok=True)  # no-op after a successful rename
        except OSError as exc:
            raise _unavailable("put", exc) from exc

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            # The row exists but the bytes do not: an integrity problem, not a client error.
            log_event("blob_missing", logging.ERROR, key=key)
            raise SightGuardError(ErrorCode.INTERNAL, "asset content is missing") from exc
        except OSError as exc:
            raise _unavailable("get", exc) from exc

    def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise _unavailable("delete", exc) from exc


@dataclass(frozen=True, slots=True)
class AssetBlobs:
    """Both places an asset's bytes can be, under the same asset ID.

    ``incoming`` holds the raw upload until the worker has normalised (or rejected) it; it may
    still carry EXIF and GPS, so it is never served. ``stored`` holds the normalised PNG.
    """

    stored: BlobStore
    incoming: BlobStore

    @classmethod
    def local(cls, root: Path) -> AssetBlobs:
        return cls(LocalBlobStore(root), LocalBlobStore(root / "incoming"))

    def delete_all(self, key: str) -> None:
        self.stored.delete(key)
        self.incoming.delete(key)
