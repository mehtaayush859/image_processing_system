"""Asset use cases: upload, read, list, download and delete, scoped to the caller's owner.

Every operation is audited (SR-42) with its outcome, including failures such as ``not_found``:
a valid key probing other owners' IDs is exactly what a reviewer wants to see. On success the
audit row is written in the same transaction as the change, so a change is never unaudited.

Uploads are asynchronous (M3). The API only does cheap checks (size, magic bytes), keeps the raw
bytes in the ``incoming`` blob area and enqueues a job in the same transaction as the asset row.
The worker (``ingest.py``) decodes in the sandbox and stores a metadata-free PNG; only that PNG is
ever served (SR-07). Uploads are idempotent per owner and SHA-256 of the bytes. The worker also
scans for prompt injection (M4): a suspicious image ends ``quarantined`` and is never served.
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

import psycopg

from sightguard.auth import Principal, Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid, new_ulid
from sightguard.imaging import sniff_format
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import (
    AssetRecord,
    AssetRepository,
    AuditEvent,
    AuditRepository,
    JobRepository,
    NewAsset,
    ScanReportRepository,
    StoredScanReport,
)
from sightguard.storage.reviews import ReviewRepository

MAX_PAGE_SIZE = 100
READY = "ready"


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


@dataclass(frozen=True, slots=True)
class Upload:
    record: AssetRecord
    created: bool  # False: the owner had already uploaded these bytes (idempotent replay)


class AssetService:
    def __init__(self, db: Database, blobs: AssetBlobs, max_assets_per_owner: int) -> None:
        self.db = db
        self.blobs = blobs
        self.max_assets_per_owner = max_assets_per_owner

    def record(self, event: AuditEvent) -> None:
        """Write one audit event in its own transaction."""
        with self.db.transaction() as conn:
            AuditRepository(conn).insert(event)

    @contextmanager
    def audited(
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

    def create(self, caller: Caller, data: bytes) -> Upload:
        """Accept an upload for ingestion, or return the owner's existing asset for these bytes.

        The raw bytes are written to ``incoming`` before the transaction and removed again if
        nothing new was committed (duplicate, quota, DB error), so no blob is orphaned.
        """
        owner = caller.principal.require_owner(Scope.ASSETS_WRITE)
        try:
            source_format = sniff_format(data).lower()  # magic bytes only; no decoding here
        except SightGuardError as err:
            self.record(caller.event("asset.create", err.code, owner, None))
            raise
        asset_id = new_ulid()
        new = NewAsset(asset_id, hashlib.sha256(data).hexdigest(), source_format)
        self.blobs.incoming.put(asset_id, data)
        created = False
        try:
            with self.db.transaction() as conn:
                record, created = AssetRepository(conn).create(
                    owner, new, self.max_assets_per_owner
                )
                if created:
                    JobRepository(conn).enqueue(asset_id)
                outcome = "ok" if created else "duplicate"
                AuditRepository(conn).insert(
                    caller.event("asset.create", outcome, owner, record.id)
                )
            return Upload(record, created)
        except SightGuardError as err:
            if err.code is not ErrorCode.UNAVAILABLE:  # cannot audit while the DB is down
                self.record(caller.event("asset.create", err.code, owner, None))
            raise
        finally:
            if not created:
                self.blobs.incoming.delete(asset_id)

    def get(self, caller: Caller, asset_id: str) -> AssetRecord:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        with self.audited(caller, "asset.read", owner, audit_id(asset_id)) as conn:
            return _found(AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None)

    def content(self, caller: Caller, asset_id: str) -> bytes:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        with self.audited(caller, "asset.content", owner, audit_id(asset_id)) as conn:
            record = _found(
                AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None
            )
            if record.status != READY:
                raise SightGuardError(ErrorCode.NOT_READY, f"asset is {record.status}, not ready")
            return self.blobs.stored.get(asset_id)

    def scan_report(self, caller: Caller, asset_id: str) -> StoredScanReport:
        """The injection scan report (M4). 409 ``not_ready`` until the worker has scanned it.

        Readable for quarantined assets too: it is how the owner learns why. Excerpts are
        untrusted text from the image, for a human reviewer, never for a model to follow.
        """
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        with self.audited(caller, "asset.scan", owner, audit_id(asset_id)) as conn:
            record = _found(
                AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None
            )
            report = ScanReportRepository(conn).get(owner, asset_id)
            if report is None:
                raise SightGuardError(ErrorCode.NOT_READY, f"asset is {record.status}, not scanned")
            return report

    def request_review(self, caller: Caller, asset_id: str) -> datetime:
        """The owner asks the operator to look at a quarantine (M14); returns when they asked.

        One open request per asset, so asking again changes nothing. No free text: the operator
        sees the asset ID and its scan report. 409 ``conflict`` unless the asset is quarantined.
        """
        owner = caller.principal.require_owner(Scope.ASSETS_WRITE)
        with self.audited(caller, "asset.review_request", owner, audit_id(asset_id)) as conn:
            record = _found(
                AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None
            )
            requested_at = ReviewRepository(conn).request(owner, asset_id)
            if requested_at is None:
                raise SightGuardError(
                    ErrorCode.CONFLICT,
                    f"asset is {record.status}; only a quarantined asset can be reviewed",
                )
            return requested_at

    def page(self, caller: Caller, limit: int, cursor: str | None) -> AssetPage:
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        if not 1 <= limit <= MAX_PAGE_SIZE:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, f"limit must be 1-{MAX_PAGE_SIZE}")
        if cursor is not None and not is_ulid(cursor):
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "invalid cursor")
        with self.audited(caller, "asset.list", owner, None) as conn:
            items = AssetRepository(conn).page(owner, limit, cursor)
        next_cursor = items[-1].id if len(items) == limit else None
        return AssetPage(items, next_cursor)

    def delete(self, caller: Caller, asset_id: str) -> None:
        """Remove the row, its job and both blobs; if a blob delete fails, the row is kept.

        A worker still processing the asset notices the row is gone when it tries to finish
        (its fenced update matches nothing) and removes what it wrote.
        """
        owner = caller.principal.require_owner(Scope.ASSETS_WRITE)
        with self.audited(caller, "asset.delete", owner, audit_id(asset_id)) as conn:
            if not (is_ulid(asset_id) and AssetRepository(conn).delete(owner, asset_id)):
                raise not_found()
            self.blobs.delete_all(asset_id)


def not_found() -> SightGuardError:
    # Same answer for "does not exist" and "belongs to someone else": no existence oracle.
    return SightGuardError(ErrorCode.NOT_FOUND, "asset not found")


def _found(record: AssetRecord | None) -> AssetRecord:
    if record is None:
        raise not_found()
    return record


def audit_id(asset_id: str) -> str | None:
    """Only well-formed IDs go into the audit log; arbitrary client strings never do."""
    return asset_id if is_ulid(asset_id) else None
