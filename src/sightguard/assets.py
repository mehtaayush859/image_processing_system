"""Asset use cases: upload, read, list, download and delete, scoped to the caller's owner.

Every operation is audited (SR-42) with its outcome, including failures such as ``not_found``:
a valid key probing other owners' IDs is exactly what a reviewer wants to see. On success the
audit row is written in the same transaction as the change, so a change is never unaudited.

Uploads are normalised in the sandbox before anything is stored (decode, strip metadata,
re-encode PNG), so the original attacker-controlled bytes are never kept or served (SR-07).
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg

from sightguard.auth import Principal, Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid, new_ulid
from sightguard.imaging import TransformSpec, sniff_format
from sightguard.sandbox import Sandbox
from sightguard.storage.blobs import BlobStore
from sightguard.storage.db import Database
from sightguard.storage.repositories import (
    AssetRecord,
    AssetRepository,
    AuditEvent,
    AuditRepository,
    NewAsset,
)

NORMALIZE = TransformSpec()  # no ops: decode, apply limits, strip metadata, re-encode as PNG
MAX_PAGE_SIZE = 100


def audit_ip(client_ip: str | None) -> str | None:
    """The caller's address if it is a real IP literal, else None (e.g. test clients)."""
    if client_ip is None:
        return None
    try:
        return str(ipaddress.ip_address(client_ip))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Caller:
    """An authenticated principal plus where the request came from (for the audit log)."""

    principal: Principal
    transport: str
    client_ip: str | None = None

    def event(
        self, action: str, outcome: str, owner_id: str | None, asset_id: str | None
    ) -> AuditEvent:
        return AuditEvent(
            action=action,
            outcome=outcome,
            transport=self.transport,
            key_id=self.principal.key_id,
            owner_id=owner_id,
            asset_id=asset_id,
            client_ip=audit_ip(self.client_ip),
        )


@dataclass(frozen=True, slots=True)
class AssetPage:
    items: list[AssetRecord]
    next_cursor: str | None


class AssetService:
    def __init__(
        self, db: Database, blobs: BlobStore, sandbox: Sandbox, max_assets_per_owner: int
    ) -> None:
        self.db = db
        self.blobs = blobs
        self.sandbox = sandbox
        self.max_assets_per_owner = max_assets_per_owner

    def record(self, event: AuditEvent) -> None:
        """Write one audit event in its own transaction."""
        with self.db.transaction() as conn:
            AuditRepository(conn).insert(event)

    @contextmanager
    def _audited(
        self, caller: Caller, action: str, owner_id: str, asset_id: str | None
    ) -> Iterator[psycopg.Connection]:
        """A transaction that records ``action`` as ok on commit, or its error code on failure."""
        try:
            with self.db.transaction() as conn:
                yield conn
                AuditRepository(conn).insert(caller.event(action, "ok", owner_id, asset_id))
        except SightGuardError as err:
            if err.code is not ErrorCode.UNAVAILABLE:  # cannot audit while the DB is down
                self.record(caller.event(action, err.code, owner_id, asset_id))
            raise

    def create(self, caller: Caller, data: bytes) -> AssetRecord:
        owner = caller.principal.require_owner(Scope.ASSETS_WRITE)
        asset_id = new_ulid()
        try:
            source_format = sniff_format(data).lower()
            normalized = self.sandbox.run(data, NORMALIZE)
        except SightGuardError as err:
            self.record(caller.event("asset.create", err.code, owner, None))
            raise
        self.blobs.put(asset_id, normalized.image)
        stored = False
        try:
            with self._audited(caller, "asset.create", owner, asset_id) as conn:
                record = AssetRepository(conn).create(
                    owner,
                    NewAsset(
                        id=asset_id,
                        sha256=hashlib.sha256(data).hexdigest(),
                        source_format=source_format,
                        width=normalized.width,
                        height=normalized.height,
                        size_bytes=len(normalized.image),
                    ),
                    self.max_assets_per_owner,
                )
            stored = True
            return record
        finally:
            if not stored:  # quota, DB error, anything: no orphaned bytes
                self.blobs.delete(asset_id)

    def get(self, caller: Caller, asset_id: str) -> AssetRecord:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        with self._audited(caller, "asset.read", owner, _audit_id(asset_id)) as conn:
            return _found(AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None)

    def content(self, caller: Caller, asset_id: str) -> bytes:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        with self._audited(caller, "asset.content", owner, _audit_id(asset_id)) as conn:
            _found(AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None)
            return self.blobs.get(asset_id)

    def page(self, caller: Caller, limit: int, cursor: str | None) -> AssetPage:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        if not 1 <= limit <= MAX_PAGE_SIZE:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, f"limit must be 1-{MAX_PAGE_SIZE}")
        if cursor is not None and not is_ulid(cursor):
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "invalid cursor")
        with self._audited(caller, "asset.list", owner, None) as conn:
            items = AssetRepository(conn).page(owner, limit, cursor)
        next_cursor = items[-1].id if len(items) == limit else None
        return AssetPage(items, next_cursor)

    def delete(self, caller: Caller, asset_id: str) -> None:
        """Remove the row and the bytes together: if the blob delete fails, the row is kept."""
        owner = caller.principal.require_owner(Scope.ASSETS_WRITE)
        with self._audited(caller, "asset.delete", owner, _audit_id(asset_id)) as conn:
            if not (is_ulid(asset_id) and AssetRepository(conn).delete(owner, asset_id)):
                raise _not_found()
            self.blobs.delete(asset_id)


def _not_found() -> SightGuardError:
    # Same answer for "does not exist" and "belongs to someone else": no existence oracle.
    return SightGuardError(ErrorCode.NOT_FOUND, "asset not found")


def _found(record: AssetRecord | None) -> AssetRecord:
    if record is None:
        raise _not_found()
    return record


def _audit_id(asset_id: str) -> str | None:
    """Only well-formed IDs go into the audit log; arbitrary client strings never do."""
    return asset_id if is_ulid(asset_id) else None
