"""The ingest worker: turns ``received`` uploads into ``ready``, ``quarantined`` or ``rejected``
assets (M3, M4).

One job at a time per process; run more processes for parallelism (claims use SKIP LOCKED).
Delivery is at least once, so every step is idempotent (see docs/concepts/m3-idempotency.md):

1. reap jobs whose worker died on their last allowed attempt -> ``rejected: processing_failed``,
   and, at most once per ``purge_interval_seconds``, apply retention: expired sign-in tokens and
   sessions, stale access requests and old audit events,
2. claim the next job (lease + attempt counted),
3. in the sandbox: decode, scan for prompt injection (OCR views + metadata), embed the image if
   it is clean (M5), normalise to PNG,
4. store the PNG under the asset ID (atomic rename: rewriting it on a retry is harmless),
5. in one transaction: fenced job update + scan report + search index row (clean only) +
   ``ready``/``quarantined`` + audit event,
6. delete the raw upload.

A rescan job (M14, queued by the operator for a quarantined asset) scans the stored PNG instead,
carries over the old report's metadata findings (the upload is gone), replaces the report (the old
one goes to history), and releases the asset to ``ready`` + indexed only if that is clean. It
never rejects or deletes: if it fails, the asset stays quarantined.

Failures: permanent errors (the file itself is bad) reject at once; transient ones (busy, storage
down, time limit, crash) are retried with exponential backoff until ``max_attempts``. A scanner
that fails is a failure like any other: nothing becomes ``ready`` unscanned (fail closed, SR-32).
"""

from __future__ import annotations

import hashlib
import logging
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from types import FrameType

import psycopg
from opentelemetry.trace import SpanKind

from sightguard.config import IngestSettings, WorkerSettings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.imaging import Limits
from sightguard.logs import configure_logging, log_event
from sightguard.sandbox import Sandbox, preload_modules
from sightguard.scan.model import ScanReport, Verdict
from sightguard.scan.models import ModelIntegrityError
from sightguard.scan.prepare import PRELOAD, Prepared, prepare, verify_models
from sightguard.scan.rescan import carry_metadata
from sightguard.storage.access import purge_access_requests, purge_audit_events
from sightguard.storage.accounts import purge_expired_credentials
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.migrate import check_current
from sightguard.storage.repositories import (
    PROCESSING_FAILED,
    RESCAN,
    AssetRepository,
    AuditEvent,
    AuditRepository,
    Job,
    JobRepository,
    ReadyAsset,
    ScanReportRepository,
)
from sightguard.storage.reviews import ReviewRepository
from sightguard.storage.search import SearchIndexRepository
from sightguard.telemetry.context import current_request_id, request_scope
from sightguard.telemetry.metrics import INGEST_JOBS, INGEST_SECONDS
from sightguard.telemetry.setup import start_telemetry
from sightguard.telemetry.tracing import links_to, mark_error, replay_stages, span

type Preparer = Callable[[bytes, Limits], Prepared]

# A stored PNG holds at most ``max_pixels`` pixels of at most 4 bytes, plus PNG framing; a
# rescan's byte limit is that bound, not the upload's (a 4032x3024 photo is stored as 26 MB).
STORED_BYTES_PER_PIXEL = 5


def prepare_stored(preparer: Preparer, data: bytes, limits: Limits) -> Prepared:
    """Run ``preparer`` on a stored PNG (a rescan): our own normalised output, not an upload.

    Only the byte limit changes. The pixel and side limits bound decoding as before, and the
    sandbox still limits memory and time.
    """
    stored = max(limits.max_bytes, limits.max_pixels * STORED_BYTES_PER_PIXEL)
    return preparer(data, replace(limits, max_bytes=stored))


# The upload itself is bad: retrying cannot help.
PERMANENT = frozenset(
    {
        ErrorCode.UNSUPPORTED_FORMAT,
        ErrorCode.CORRUPT_IMAGE,
        ErrorCode.PAYLOAD_TOO_LARGE,
        ErrorCode.LIMIT_EXCEEDED,
    }
)
INJECTION_SUSPECTED = "injection_suspected"  # status_reason of a quarantined asset
RELEASED = "released"  # a rescan found a quarantined asset clean
SUCCEEDED = frozenset({"ok", "quarantined", RELEASED})  # outcomes that end with a stored asset


def _event(job: Job, outcome: str) -> AuditEvent:
    return AuditEvent(
        action="asset.rescan" if job.kind == RESCAN else "asset.ingest",
        outcome=outcome,
        transport="worker",
        owner_id=job.owner_id,
        asset_id=job.asset_id,
        request_id=job.request_id or current_request_id(),
    )


class IngestWorker:
    def __init__(  # noqa: PLR0913  (all collaborators are explicit, for testing)
        self,
        db: Database,
        blobs: AssetBlobs,
        sandbox: Sandbox,
        settings: IngestSettings,
        preparer: Preparer,
        *,
        threshold: float,
    ) -> None:
        self.db = db
        self.blobs = blobs
        self.sandbox = sandbox
        self.settings = settings
        self.preparer = preparer  # must be picklable: it runs in the sandbox child
        self.threshold = threshold  # the scanner's: a rescan re-decides with carried findings
        self._next_purge = 0.0  # monotonic time of the next credential purge: the first pass

    def run(self, stop: threading.Event) -> None:
        """Process jobs until ``stop`` is set; the job in hand is always finished first."""
        log_event("worker_started")
        while not stop.is_set():
            try:
                worked = self.run_once()
            except SightGuardError as err:  # DB or disk outage: the lease protects the job
                log_event("worker_error", logging.WARNING, code=err.code)
                worked = False
            if not worked:
                stop.wait(self.settings.poll_seconds)
        log_event("worker_stopped")

    def run_once(self) -> bool:
        """Reap (and purge, when due), then process at most one job. True if a job was
        processed."""
        self._reap()
        self._apply_retention()
        with self.db.transaction() as conn:
            job = JobRepository(conn).claim(self.settings.lease_seconds, self.settings.max_attempts)
        if job is None:
            return False
        # The upload's request ID carries over, so its logs and audit events join this job's.
        # Its span ended long ago: this trace links to it instead of continuing it.
        with (
            request_scope(job.request_id),
            span(
                "ingest.job",
                {
                    "sightguard.asset_id": job.asset_id,
                    "sightguard.attempt": job.attempts,
                    "sightguard.job_kind": job.kind,
                },
                kind=SpanKind.CONSUMER,
                links=links_to(job.traceparent),
            ) as current,
        ):
            started = time.perf_counter()
            outcome, risk = self._rescan(job) if job.kind == RESCAN else self._process(job)
            seconds = time.perf_counter() - started
            current.set_attribute("sightguard.outcome", outcome)
            if risk is not None:
                current.set_attribute("sightguard.risk_score", risk)
            if outcome not in SUCCEEDED:
                mark_error(current, outcome)
            INGEST_JOBS.labels(outcome).inc()
            INGEST_SECONDS.observe(seconds)
            log_event(  # never the scanned text: it is attacker-controlled (SR-31)
                "ingest",
                asset_id=job.asset_id,
                kind=job.kind,
                attempt=job.attempts,
                outcome=outcome,
                risk_score=risk,
                duration_ms=round(seconds * 1000, 1),
            )
        return True

    def _process(self, job: Job) -> tuple[str, float | None]:
        """Returns the outcome and, once the image was scanned, its risk score."""
        try:
            prepared = self.sandbox.call(self.preparer, self.blobs.incoming.get(job.asset_id))
            replay_stages(prepared.stages)  # the child's decode/scan/embed/normalize timings
            result, report = prepared.normalized, prepared.report
            self.blobs.stored.put(job.asset_id, result.image)
        except SightGuardError as err:
            return self._failed(job, err.code), None
        ready = ReadyAsset(
            width=result.width,
            height=result.height,
            size_bytes=len(result.image),
            content_sha256=hashlib.sha256(result.image).hexdigest(),
            captured_at=result.captured_at,
        )
        quarantined = report.verdict is Verdict.QUARANTINED
        outcome = "quarantined" if quarantined else "ok"
        with self.db.transaction() as conn:
            owned = JobRepository(conn).finish(job)
            if owned:
                ScanReportRepository(conn).insert(job.owner_id, job.asset_id, report)
                assets = AssetRepository(conn)
                if quarantined:  # stored for review, never served or indexed (SR-22)
                    assets.mark_quarantined(job.owner_id, job.asset_id, ready, INJECTION_SUSPECTED)
                else:
                    SearchIndexRepository(conn).insert(
                        job.owner_id, job.asset_id, report.ocr_text, prepared.embedding
                    )
                    assets.mark_ready(job.owner_id, job.asset_id, ready)
                AuditRepository(conn).insert(_event(job, outcome))
        if not owned:
            return self._lost(job), report.risk_score
        self.blobs.incoming.delete(job.asset_id)
        return outcome, report.risk_score

    def _rescan(self, job: Job) -> tuple[str, float | None]:
        """Scan the stored PNG of a quarantined asset again; release it if now clean."""
        try:
            stored = self.blobs.stored.get(job.asset_id)
            prepared = self.sandbox.call(partial(prepare_stored, self.preparer), stored)
            replay_stages(prepared.stages)
        except SightGuardError as err:
            return self._failed(job, err.code), None
        with self.db.transaction() as conn:
            jobs = JobRepository(conn)
            owned = jobs.hold(job)
            if owned:  # replace_scan_report requires the job to be running: finish after it
                report = self._replace_report(conn, job, prepared)
                jobs.finish(job)  # cannot be fenced: the row is locked
        if not owned:
            return self._lost(job), prepared.report.risk_score
        return (RELEASED if report.verdict is Verdict.CLEAN else "quarantined"), report.risk_score

    def _replace_report(self, conn: psycopg.Connection, job: Job, prepared: Prepared) -> ScanReport:
        """In the job's transaction: the new report replaces the old, a clean one releases the
        asset, and the owner's review request is answered. Raises (rolling back) if the asset
        has no report or is no longer quarantined: only this worker changes either."""
        reports = ScanReportRepository(conn)
        previous = reports.get(job.owner_id, job.asset_id)
        if previous is None:
            raise SightGuardError(ErrorCode.INTERNAL, "quarantined asset has no scan report")
        report = carry_metadata(prepared.report, previous.findings, self.threshold)
        reports.replace(job.owner_id, job.asset_id, report)
        released = report.verdict is Verdict.CLEAN
        if released:
            if not AssetRepository(conn).release(job.owner_id, job.asset_id):
                raise SightGuardError(ErrorCode.CONFLICT, "asset is no longer quarantined")
            SearchIndexRepository(conn).insert(
                job.owner_id, job.asset_id, report.ocr_text, prepared.embedding
            )
        ReviewRepository(conn).close(job.owner_id, job.asset_id)
        AuditRepository(conn).insert(_event(job, RELEASED if released else "quarantined"))
        return report

    def _failed(self, job: Job, code: ErrorCode) -> str:
        """Give up on a permanent error or the last attempt; otherwise schedule a retry.

        Giving up rejects an upload and deletes its files; a failed rescan leaves the asset
        quarantined with its stored PNG, which is the only copy."""
        final = code in PERMANENT or job.attempts >= self.settings.max_attempts
        reason = code.value if code in PERMANENT else PROCESSING_FAILED
        delay = self.settings.retry_base_seconds * 2 ** (job.attempts - 1)
        rescan = job.kind == RESCAN
        with self.db.transaction() as conn:
            jobs = JobRepository(conn)
            owned = jobs.finish(job, failed_with=code) if final else jobs.retry(job, code, delay)
            if owned and final:
                if not rescan:
                    AssetRepository(conn).mark_rejected(job.owner_id, job.asset_id, reason)
                AuditRepository(conn).insert(_event(job, reason))
        if not owned:
            return self._lost(job)
        if not final:
            return f"retry:{code}"
        if not rescan:
            self.blobs.delete_all(job.asset_id)  # raw upload, and a PNG if storing it failed late
        return reason

    def _lost(self, job: Job) -> str:
        """Our claim was superseded: the asset was deleted, or our lease expired and another
        worker took over. Only in the first case are our bytes garbage."""
        with self.db.transaction() as conn:
            gone = AssetRepository(conn).get(job.owner_id, job.asset_id) is None
        if gone:
            self.blobs.delete_all(job.asset_id)
        log_event("ingest_claim_lost", logging.WARNING, asset_id=job.asset_id, deleted=gone)
        return "lost"

    def _reap(self) -> None:
        with self.db.transaction() as conn:
            reaped = JobRepository(conn).reap(self.settings.max_attempts)
            for job in reaped:
                if job.kind != RESCAN:  # a rescan that keeps crashing leaves it quarantined
                    AssetRepository(conn).mark_rejected(
                        job.owner_id, job.asset_id, PROCESSING_FAILED
                    )
                AuditRepository(conn).insert(_event(job, PROCESSING_FAILED))
        for job in reaped:
            if job.kind != RESCAN:
                self.blobs.delete_all(job.asset_id)
            INGEST_JOBS.labels(PROCESSING_FAILED).inc()
            with request_scope(job.request_id):
                log_event("ingest_reaped", logging.WARNING, asset_id=job.asset_id)

    def _apply_retention(self) -> None:
        """Delete expired login tokens and sessions, access requests older than
        ``access_request_days`` and audit events older than ``audit_retention_days`` (unless 0),
        at most once per purge interval.

        The next run is scheduled before the queries, so a database outage is retried an interval
        later instead of on every poll. Logs counts only: never a token, session or email.
        """
        settings = self.settings
        now = time.monotonic()
        if settings.purge_interval_seconds == 0 or now < self._next_purge:
            return
        self._next_purge = now + settings.purge_interval_seconds
        with self.db.transaction() as conn:
            purged = purge_expired_credentials(conn)
            requests = purge_access_requests(conn, settings.access_request_days)
            audit = (
                purge_audit_events(conn, settings.audit_retention_days)
                if settings.audit_retention_days
                else 0
            )
        if purged.login_tokens or purged.sessions or requests or audit:
            log_event(
                "retention_applied",
                login_tokens=purged.login_tokens,
                sessions=purged.sessions,
                access_requests=requests,
                audit_events=audit,
            )


def main() -> None:
    """Entry point ``sightguard-worker``. SIGTERM/SIGINT stop it after the current job."""
    configure_logging()
    settings = WorkerSettings()  # type: ignore[call-arg]  # values come from the environment
    start_telemetry(settings.telemetry, "sightguard-worker")
    db = Database(settings.database_url.get_secret_value(), pool_size=settings.db_pool_size)
    db.open()
    stop = threading.Event()

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log_event("worker_stopping", signal=signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        with db.transaction() as conn:
            check_current(conn)
        # Refuse to start on a tampered or missing model (SR-51).
        verify_models(settings.scan, settings.search)
        preload_modules(*PRELOAD)
        worker = IngestWorker(
            db,
            AssetBlobs.local(settings.blob_dir),
            Sandbox(settings.limits),
            settings.ingest,
            partial(prepare, settings=settings.scan, search=settings.search),
            threshold=settings.scan.threshold,
        )
        worker.run(stop)
    except ModelIntegrityError as err:
        log_event("worker_model_integrity", logging.CRITICAL, error=str(err))
        raise SystemExit(1) from err
    finally:
        db.close()
