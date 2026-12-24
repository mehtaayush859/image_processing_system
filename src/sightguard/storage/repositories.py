"""SQL for owners, keys, assets and audit events. Each repository wraps one open transaction.

Tenant isolation (SR-13, AB7) lives here: every ``AssetRepository`` method takes ``owner_id`` as
its first argument and every statement filters on it. There is deliberately no way to load an
asset by ID alone. Queries use server-side parameters only, never string formatting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from datetime import datetime

import psycopg
from psycopg import sql
from psycopg.rows import class_row
from psycopg.types.json import Jsonb

from sightguard.auth import ApiKeyRecord, Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.telemetry.context import current_request_id
from sightguard.telemetry.tracing import current_traceparent

OWNER_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")  # same rule as the owners CHECK
_QUOTA_LOCK_CLASS = 1  # two-int advisory-lock space, separate from the migration lock
# status_reason once the worker's retries are used up: transient, so a re-upload retries it.
PROCESSING_FAILED = "processing_failed"
INGEST, RESCAN = "ingest", "rescan"  # ingest_jobs.kind


@dataclass(frozen=True, slots=True)
class AssetRecord:
    id: str
    owner_id: str
    sha256: str  # of the upload: the idempotency key
    source_format: str
    status: str
    status_reason: str | None
    width: int | None  # derived fields: set by the worker when the asset becomes ready
    height: int | None
    size_bytes: int | None
    content_sha256: str | None
    captured_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewAsset:
    """What the API knows at upload time; the worker fills in the rest."""

    id: str
    sha256: str
    source_format: str


@dataclass(frozen=True, slots=True)
class ReadyAsset:
    """The derived fields the worker records when normalisation succeeds."""

    width: int
    height: int
    size_bytes: int
    content_sha256: str
    captured_at: datetime | None


@dataclass(frozen=True, slots=True)
class StoredScanReport:
    """An asset's current scan report (one per asset; a rescan replaces it, keeping history)."""

    asset_id: str
    risk_score: float
    verdict: Verdict
    findings: tuple[Finding, ...]
    scanner_version: str
    created_at: datetime
    review_requested_at: datetime | None = None  # the owner's open review request (M14)


@dataclass(frozen=True, slots=True)
class Job:
    """A claimed ingest job. ``attempts`` is the fencing token for finishing it."""

    asset_id: str
    owner_id: str
    attempts: int
    request_id: str | None = None  # of the upload that queued it (correlation, M9)
    traceparent: str | None = None  # the upload's span, linked from the worker's trace
    kind: str = INGEST  # INGEST an upload, or RESCAN the stored PNG of a quarantined asset (M14)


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
    request_id: str | None = field(default_factory=current_request_id)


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


_ASSET_COLUMNS = sql.SQL(", ").join(sql.Identifier(f.name) for f in fields(AssetRecord))


class AssetRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _one(self, query: sql.Composed, params: tuple[object, ...]) -> AssetRecord | None:
        cur = self._conn.cursor(row_factory=class_row(AssetRecord))
        return cur.execute(query, params).fetchone()

    def create(self, owner_id: str, asset: NewAsset, max_assets: int) -> tuple[AssetRecord, bool]:
        """Insert ``asset`` as ``received``; return ``(record, created)``.

        Idempotent per owner and upload hash: if the owner already has these bytes, the existing
        asset is returned with ``created=False`` and the quota is not charged. The exception is an
        asset rejected as ``processing_failed``: it is replaced, so uploading again retries it.
        A per-owner advisory lock serialises check-then-insert, so concurrent uploads can neither
        overshoot the quota nor race the unique ``(owner_id, sha256)`` index.
        """
        self._conn.execute(
            "SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_QUOTA_LOCK_CLASS, owner_id)
        )
        existing = self._one(
            sql.SQL("SELECT {} FROM assets WHERE owner_id = %s AND sha256 = %s").format(
                _ASSET_COLUMNS
            ),
            (owner_id, asset.sha256),
        )
        if existing is not None:
            if (existing.status, existing.status_reason) != ("rejected", PROCESSING_FAILED):
                return existing, False
            # Retries ran out on a transient failure (time limit, crash): its blobs are gone, so
            # the same bytes may try again as a new asset. Permanent rejections stay put.
            self.delete(owner_id, existing.id)
        count = _returned(
            self._conn.execute(
                "SELECT count(*) FROM assets WHERE owner_id = %s", (owner_id,)
            ).fetchone()
        )[0]
        if count >= max_assets:
            raise SightGuardError(
                ErrorCode.QUOTA_EXCEEDED, f"asset quota reached ({max_assets}); delete some first"
            )
        created = self._one(
            sql.SQL(
                "INSERT INTO assets (id, owner_id, sha256, source_format, status) "
                "VALUES (%s, %s, %s, %s, 'received') RETURNING {}"
            ).format(_ASSET_COLUMNS),
            (asset.id, owner_id, asset.sha256, asset.source_format),
        )
        return _returned(created), True

    def get(self, owner_id: str, asset_id: str) -> AssetRecord | None:
        return self._one(
            sql.SQL("SELECT {} FROM assets WHERE owner_id = %s AND id = %s").format(_ASSET_COLUMNS),
            (owner_id, asset_id),
        )

    def owner_of(self, asset_id: str) -> str | None:
        """Admin only (moderation): the owner of any asset, or None if there is no such asset."""
        row = self._conn.execute(
            "SELECT owner_id FROM assets WHERE id = %s", (asset_id,)
        ).fetchone()
        return None if row is None else str(row[0])

    def page(self, owner_id: str, limit: int, before: str | None) -> list[AssetRecord]:
        """Newest first. ``before`` is the last ID of the previous page (keyset pagination)."""
        cur = self._conn.cursor(row_factory=class_row(AssetRecord))
        return cur.execute(
            sql.SQL(
                "SELECT {} FROM assets WHERE owner_id = %s AND (%s::text IS NULL OR id < %s) "
                "ORDER BY id DESC LIMIT %s"
            ).format(_ASSET_COLUMNS),
            (owner_id, before, before, limit),
        ).fetchall()

    def delete(self, owner_id: str, asset_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM assets WHERE owner_id = %s AND id = %s", (owner_id, asset_id)
        )
        return cur.rowcount == 1

    def mark_ready(self, owner_id: str, asset_id: str, ready: ReadyAsset) -> None:
        """Worker only (the app role has no UPDATE on assets); needs a clean scan report first."""
        self._mark_processed(owner_id, asset_id, ready, "ready", None)

    def mark_quarantined(
        self, owner_id: str, asset_id: str, ready: ReadyAsset, reason: str
    ) -> None:
        """Worker only; needs a quarantined scan report first. ``reason`` is a code."""
        self._mark_processed(owner_id, asset_id, ready, "quarantined", reason)

    def _mark_processed(
        self, owner_id: str, asset_id: str, ready: ReadyAsset, status: str, reason: str | None
    ) -> None:
        self._conn.execute(
            "UPDATE assets SET status = %s, status_reason = %s, width = %s, height = %s, "
            "size_bytes = %s, content_sha256 = %s, captured_at = %s "
            "WHERE owner_id = %s AND id = %s",
            (
                status,
                reason,
                ready.width,
                ready.height,
                ready.size_bytes,
                ready.content_sha256,
                ready.captured_at,
                owner_id,
                asset_id,
            ),
        )

    def release(self, owner_id: str, asset_id: str) -> bool:
        """Worker only: a quarantined asset whose rescan came back clean becomes ready (M14).

        Needs the clean report first (gate trigger). Dimensions stay: the stored PNG is unchanged.
        False if the asset is no longer quarantined.
        """
        cur = self._conn.execute(
            "UPDATE assets SET status = 'ready', status_reason = NULL "
            "WHERE owner_id = %s AND id = %s AND status = 'quarantined'",
            (owner_id, asset_id),
        )
        return cur.rowcount == 1

    def mark_rejected(self, owner_id: str, asset_id: str, reason: str) -> None:
        """Worker only. ``reason`` is an error code, never free text."""
        self._conn.execute(
            "UPDATE assets SET status = 'rejected', status_reason = %s "
            "WHERE owner_id = %s AND id = %s",
            (reason, owner_id, asset_id),
        )


def _finding_json(finding: Finding) -> dict[str, object]:
    return {
        "rule": finding.rule,
        "source": finding.source.value,
        "views": list(finding.views),
        "score": finding.score,
        "excerpt": finding.excerpt,
    }


def _finding(row: dict[str, object]) -> Finding:
    views, score = row["views"], row["score"]
    if not isinstance(views, list) or not isinstance(score, int | float):
        raise TypeError("malformed scan finding")  # written only by _finding_json
    return Finding(
        rule=str(row["rule"]),
        source=Source(str(row["source"])),
        views=tuple(str(v) for v in views),
        score=float(score),
        excerpt=str(row["excerpt"]),
    )


class ScanReportRepository:
    """Scan reports, scoped by owner like assets (SR-13). Only the worker can write them."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, owner_id: str, asset_id: str, report: ScanReport) -> None:
        self._conn.execute(
            "INSERT INTO scan_reports "
            "(asset_id, owner_id, risk_score, verdict, findings, scanner_version) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            self._params(owner_id, asset_id, report),
        )

    def replace(self, owner_id: str, asset_id: str, report: ScanReport) -> None:
        """A rescan's report becomes current; the old one moves to ``scan_report_history``."""
        self._conn.execute(
            "SELECT replace_scan_report(%s, %s, %s, %s, %s, %s)",
            self._params(owner_id, asset_id, report),
        )

    @staticmethod
    def _params(owner_id: str, asset_id: str, report: ScanReport) -> tuple[object, ...]:
        return (
            asset_id,
            owner_id,
            report.risk_score,
            report.verdict.value,
            Jsonb([_finding_json(f) for f in report.findings]),
            report.scanner_version,
        )

    def get(self, owner_id: str, asset_id: str) -> StoredScanReport | None:
        row = self._conn.execute(
            "SELECT r.asset_id, r.risk_score, r.verdict, r.findings, r.scanner_version, "
            "r.created_at, q.requested_at "
            "FROM scan_reports AS r LEFT JOIN review_requests AS q "
            "ON q.asset_id = r.asset_id AND q.owner_id = r.owner_id "
            "WHERE r.owner_id = %s AND r.asset_id = %s",
            (owner_id, asset_id),
        ).fetchone()
        if row is None:
            return None
        asset, risk, verdict, findings, version, created_at, requested_at = row
        return StoredScanReport(
            asset_id=asset,
            risk_score=risk,
            verdict=Verdict(verdict),
            findings=tuple(_finding(f) for f in findings),
            scanner_version=version,
            created_at=created_at,
            review_requested_at=requested_at,
        )


class JobRepository:
    """The ingest queue (ADR-0012): at-least-once delivery with leases and fencing."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def enqueue(self, asset_id: str) -> None:
        """Called in the transaction that inserts the asset, so neither exists without the other.

        Stores the current request ID and span so the worker's logs, audit events and trace can
        be tied back to the upload (M9).
        """
        self._conn.execute(
            "INSERT INTO ingest_jobs (asset_id, request_id, traceparent) VALUES (%s, %s, %s)",
            (asset_id, current_request_id(), current_traceparent()),
        )

    def queue_rescan(self, asset_id: str) -> bool:
        """Admin only (M14): queue a rescan of one quarantined asset's stored PNG.

        Re-uses the asset's job row, so only a finished one (``done``/``failed``) is re-queued: a
        job still queued or running is left alone. False if the asset is not quarantined or its
        job is not finished.
        """
        return bool(self._queue_rescans(sql.SQL("AND j.asset_id = %s"), (asset_id,)))

    def queue_all_rescans(self) -> list[tuple[str, str]]:
        """Admin only (M14): queue a rescan of every quarantined asset whose job is finished;
        returns their (asset ID, owner ID) pairs, by asset ID."""
        return self._queue_rescans(sql.SQL(""), ())

    def _queue_rescans(
        self, only: sql.Composable, params: tuple[str, ...]
    ) -> list[tuple[str, str]]:
        rows = self._conn.execute(
            sql.SQL(
                "UPDATE ingest_jobs AS j SET kind = 'rescan', state = 'queued', attempts = 0, "
                "last_error = NULL, run_after = now(), request_id = %s, traceparent = %s, "
                "updated_at = now() FROM assets AS a "
                "WHERE a.id = j.asset_id AND a.status = 'quarantined' "
                "AND j.state IN ('done', 'failed') {} RETURNING j.asset_id, a.owner_id"
            ).format(only),
            (current_request_id(), current_traceparent(), *params),
        ).fetchall()
        return sorted((str(asset), str(owner)) for asset, owner in rows)

    def claim(self, lease_seconds: float, max_attempts: int) -> Job | None:
        """Take the next due job, or a crashed worker's job whose lease expired.

        ``SKIP LOCKED`` lets many workers claim concurrently without blocking or double-claiming.
        Attempts are counted here, at claim time, so a job that crashes its worker still uses
        them up instead of looping forever.
        """
        row = self._conn.execute(
            "UPDATE ingest_jobs AS j SET state = 'running', attempts = j.attempts + 1, "
            "locked_until = now() + make_interval(secs => %s), updated_at = now() "
            "FROM assets AS a "
            "WHERE a.id = j.asset_id AND j.asset_id = ("
            "  SELECT asset_id FROM ingest_jobs "
            "  WHERE (state = 'queued' AND run_after <= now()) "
            "     OR (state = 'running' AND locked_until < now() AND attempts < %s) "
            "  ORDER BY run_after LIMIT 1 FOR UPDATE SKIP LOCKED"
            ") RETURNING j.asset_id, a.owner_id, j.attempts, j.request_id, j.traceparent, "
            "j.kind",
            (lease_seconds, max_attempts),
        ).fetchone()
        return None if row is None else Job(*row)

    def reap(self, max_attempts: int) -> list[Job]:
        """Fail jobs whose lease expired after their last allowed attempt (crashed every time)."""
        rows = self._conn.execute(
            "UPDATE ingest_jobs AS j SET state = 'failed', locked_until = NULL, "
            "last_error = 'lease_expired', updated_at = now() "
            "FROM assets AS a "
            "WHERE a.id = j.asset_id AND j.state = 'running' AND j.locked_until < now() "
            "AND j.attempts >= %s "
            "RETURNING j.asset_id, a.owner_id, j.attempts, j.request_id, j.traceparent, j.kind",
            (max_attempts,),
        ).fetchall()
        return [Job(*row) for row in rows]

    def hold(self, job: Job) -> bool:
        """Lock this claim's job row until the transaction ends. False if it is no longer owned.
        A rescan holds the row while it replaces the report (which needs it running), then
        finishes it."""
        row = self._conn.execute(
            "SELECT 1 FROM ingest_jobs WHERE asset_id = %s AND state = 'running' AND attempts = %s "
            "FOR UPDATE",
            (job.asset_id, job.attempts),
        ).fetchone()
        return row is not None

    def finish(self, job: Job, *, failed_with: str | None = None) -> bool:
        """Mark the job done (or failed). False if this claim no longer owns it (fenced)."""
        cur = self._conn.execute(
            "UPDATE ingest_jobs SET state = %s, last_error = %s, locked_until = NULL, "
            "updated_at = now() WHERE asset_id = %s AND state = 'running' AND attempts = %s",
            ("failed" if failed_with else "done", failed_with, job.asset_id, job.attempts),
        )
        return cur.rowcount == 1

    def retry(self, job: Job, error: str, delay_seconds: float) -> bool:
        """Release the job for another attempt after ``delay_seconds``. False if fenced."""
        cur = self._conn.execute(
            "UPDATE ingest_jobs SET state = 'queued', last_error = %s, locked_until = NULL, "
            "run_after = now() + make_interval(secs => %s), updated_at = now() "
            "WHERE asset_id = %s AND state = 'running' AND attempts = %s",
            (error, delay_seconds, job.asset_id, job.attempts),
        )
        return cur.rowcount == 1


class AuditRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, event: AuditEvent) -> str:
        event_id = new_ulid()
        self._conn.execute(
            "INSERT INTO audit_events "
            "(id, action, outcome, transport, key_id, owner_id, asset_id, client_ip, request_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                event_id,
                event.action,
                event.outcome,
                event.transport,
                event.key_id,
                event.owner_id,
                event.asset_id,
                event.client_ip,
                event.request_id,
            ),
        )
        return event_id
