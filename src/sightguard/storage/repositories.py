"""SQL for owners, keys, assets and audit events. Each repository wraps one open transaction.

Tenant isolation (SR-13, AB7) lives here: every ``AssetRepository`` method takes ``owner_id`` as
its first argument and every statement filters on it. There is deliberately no way to load an
asset by ID alone. Queries use server-side parameters only, never string formatting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.rows import class_row

from sightguard.auth import ApiKeyRecord, Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid

OWNER_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")  # same rule as the owners CHECK
_QUOTA_LOCK_CLASS = 1  # two-int advisory-lock space, separate from the migration lock


@dataclass(frozen=True, slots=True)
class AssetRecord:
    id: str
    owner_id: str
    sha256: str
    source_format: str
    width: int
    height: int
    size_bytes: int
    status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewAsset:
    """What the service knows before insert; owner, status and timestamp are set by ``create``."""

    id: str
    sha256: str
    source_format: str
    width: int
    height: int
    size_bytes: int


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """One security-relevant action. Holds IDs only: no image bytes, keys or free text (SR-40)."""

    action: str
    outcome: str
    transport: str
    key_id: str | None = None
    owner_id: str | None = None
    asset_id: str | None = None
    client_ip: str | None = None  # must already be a valid IP literal (or None)


def _returned[T](row: T | None) -> T:
    """Unwrap the row of an ``INSERT/UPDATE ... RETURNING`` that must have matched."""
    if row is None:
        raise RuntimeError("statement returned no row")
    return row


class OwnerRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def ensure(self, name: str) -> str:
        """Return the owner ID for ``name``, creating the owner on first use (admin only)."""
        row = self._conn.execute(
            "INSERT INTO owners (id, name) VALUES (%s, %s) "
            "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            (new_ulid(), name),
        ).fetchone()
        return str(_returned(row)[0])


class KeyRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def find(self, key_id: str) -> ApiKeyRecord | None:
        row = self._conn.execute(
            "SELECT id, key_hash, scopes, owner_id, expires_at, revoked_at "
            "FROM api_keys WHERE id = %s",
            (key_id,),
        ).fetchone()
        if row is None:
            return None
        id_, key_hash, scopes, owner_id, expires_at, revoked_at = row
        return ApiKeyRecord(
            id=id_,
            hash=key_hash,
            scopes=frozenset(Scope(s) for s in scopes),
            owner_id=owner_id,
            expires_at=expires_at,
            revoked_at=revoked_at,
        )

    def insert(self, record: ApiKeyRecord) -> None:
        """Store a key bound to an owner (admin only; the app role cannot insert keys)."""
        self._conn.execute(
            "INSERT INTO api_keys (id, owner_id, key_hash, scopes, expires_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                record.id,
                record.owner_id,
                record.hash,
                sorted(record.scopes),
                record.expires_at,
            ),
        )

    def revoke(self, key_id: str) -> str | None:
        """Revoke an active key; return its owner ID, or None if unknown or already revoked."""
        row = self._conn.execute(
            "UPDATE api_keys SET revoked_at = now() "
            "WHERE id = %s AND revoked_at IS NULL RETURNING owner_id",
            (key_id,),
        ).fetchone()
        return None if row is None else str(row[0])


class AssetRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _query(self) -> psycopg.Cursor[AssetRecord]:
        return self._conn.cursor(row_factory=class_row(AssetRecord))

    def create(self, owner_id: str, asset: NewAsset, max_assets: int) -> AssetRecord:
        """Insert ``asset`` with status ``received`` unless the owner is at quota.

        A per-owner advisory lock serialises count-then-insert, so concurrent uploads cannot
        overshoot the quota.
        """
        self._conn.execute(
            "SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_QUOTA_LOCK_CLASS, owner_id)
        )
        count = _returned(
            self._conn.execute(
                "SELECT count(*) FROM assets WHERE owner_id = %s", (owner_id,)
            ).fetchone()
        )[0]
        if count >= max_assets:
            raise SightGuardError(
                ErrorCode.QUOTA_EXCEEDED, f"asset quota reached ({max_assets}); delete some first"
            )
        return _returned(
            self._query()
            .execute(
                "INSERT INTO assets "
                "(id, owner_id, sha256, source_format, width, height, size_bytes, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'received') "
                "RETURNING id, owner_id, sha256, source_format, width, height, size_bytes, "
                "status, created_at",
                (
                    asset.id,
                    owner_id,
                    asset.sha256,
                    asset.source_format,
                    asset.width,
                    asset.height,
                    asset.size_bytes,
                ),
            )
            .fetchone()
        )

    def get(self, owner_id: str, asset_id: str) -> AssetRecord | None:
        return (
            self._query()
            .execute(
                "SELECT id, owner_id, sha256, source_format, width, height, size_bytes, "
                "status, created_at FROM assets WHERE owner_id = %s AND id = %s",
                (owner_id, asset_id),
            )
            .fetchone()
        )

    def page(self, owner_id: str, limit: int, before: str | None) -> list[AssetRecord]:
        """Newest first. ``before`` is the last ID of the previous page (keyset pagination)."""
        return (
            self._query()
            .execute(
                "SELECT id, owner_id, sha256, source_format, width, height, size_bytes, "
                "status, created_at FROM assets "
                "WHERE owner_id = %s AND (%s::text IS NULL OR id < %s) "
                "ORDER BY id DESC LIMIT %s",
                (owner_id, before, before, limit),
            )
            .fetchall()
        )

    def delete(self, owner_id: str, asset_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM assets WHERE owner_id = %s AND id = %s", (owner_id, asset_id)
        )
        return cur.rowcount == 1


class AuditRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, event: AuditEvent) -> str:
        event_id = new_ulid()
        self._conn.execute(
            "INSERT INTO audit_events "
            "(id, action, outcome, transport, key_id, owner_id, asset_id, client_ip) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                event_id,
                event.action,
                event.outcome,
                event.transport,
                event.key_id,
                event.owner_id,
                event.asset_id,
                event.client_ip,
            ),
        )
        return event_id
