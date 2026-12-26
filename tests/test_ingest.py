"""The ingest worker and queue on real Postgres (M3, ADR-0012).

Covers at-least-once delivery without double processing, lease reclaim after a crash, fencing of a
stale claim, backoff and the retry cap, the reaper, deletes racing the worker, graceful stop and
the worker role's least privilege.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import psycopg
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from prometheus_client import REGISTRY
from psycopg import errors, sql
from pydantic import SecretStr, ValidationError

from sightguard.config import IngestSettings, WorkerLimits, WorkerSettings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid, new_ulid
from sightguard.imaging import Limits
from sightguard.ingest import (
    INJECTION_SUSPECTED,
    IngestWorker,
    Preparer,
    main,
)
from sightguard.logs import JsonFormatter
from sightguard.sandbox import Sandbox
from sightguard.scan.model import Verdict
from sightguard.scan.prepare import Prepared
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import (
    PROCESSING_FAILED,
    AssetRecord,
    AssetRepository,
    Job,
    JobRepository,
    NewAsset,
    OwnerRepository,
    ScanReportRepository,
)
from sightguard.storage.reviews import ReviewRepository
from sightguard.telemetry.context import request_scope
from sightguard.telemetry.tracing import span
from tests import preparers
from tests.conftest import PgUrls
from tests.images import text_png, unique_png
from tests.spans import named

LIMITS = Limits(wall_seconds=10.0)
FAST = IngestSettings(poll_seconds=0.05, retry_base_seconds=0.0)


def unavailable(data: bytes, limits: Limits) -> Prepared:
    """A preparer that always hits a transient error (module level: must pickle)."""
    raise SightGuardError(ErrorCode.UNAVAILABLE, "storage down")


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@pytest.fixture(autouse=True)
def empty_queue(admin: psycopg.Connection) -> None:
    """Start each test with no jobs. The database is shared by the whole session, and other
    modules' uploads leave jobs queued whose blobs live in their own temporary folders: a worker
    here would claim those first (oldest due wins) and never reach this test's job."""
    admin.execute("DELETE FROM ingest_jobs")


@pytest.fixture
def app_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.app, pool_size=2)
    db.open()
    yield db
    db.close()


@pytest.fixture
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=4)
    db.open()
    yield db
    db.close()


@pytest.fixture
def blobs(tmp_path: Path) -> AssetBlobs:
    return AssetBlobs.local(tmp_path)


@pytest.fixture
def owner(admin: psycopg.Connection) -> str:
    return OwnerRepository(admin).ensure(f"w-{new_ulid().lower()}")


def make_worker(
    db: Database,
    blobs: AssetBlobs,
    settings: IngestSettings = FAST,
    preparer: Preparer = preparers.clean,
    sandbox: Sandbox | None = None,
) -> IngestWorker:
    return IngestWorker(
        db, blobs, sandbox or Sandbox(LIMITS), settings, preparer, threshold=preparers.THRESHOLD
    )


def submit(app_db: Database, blobs: AssetBlobs, owner: str, data: bytes | None = None) -> str:
    """What the API does on upload: raw blob, then row + job in one transaction."""
    asset_id = new_ulid()
    blobs.incoming.put(asset_id, data or unique_png())
    with app_db.transaction() as conn:
        _, created = AssetRepository(conn).create(
            owner, NewAsset(asset_id, secrets.token_hex(32), "png"), max_assets=1000
        )
        assert created
        JobRepository(conn).enqueue(asset_id)
    return asset_id


def asset(app_db: Database, owner: str, asset_id: str) -> AssetRecord | None:
    with app_db.transaction() as conn:
        return AssetRepository(conn).get(owner, asset_id)


def job_row(admin: psycopg.Connection, asset_id: str) -> tuple[object, ...] | None:
    return admin.execute(
        "SELECT state, attempts, last_error, run_after > now() FROM ingest_jobs "
        "WHERE asset_id = %s",
        (asset_id,),
    ).fetchone()


def ingest_audits(admin: psycopg.Connection, asset_id: str) -> list[str]:
    rows = admin.execute(
        "SELECT outcome FROM audit_events WHERE action = 'asset.ingest' AND asset_id = %s "
        "AND transport = 'worker' ORDER BY ts, id",
        (asset_id,),
    ).fetchall()
    return [outcome for (outcome,) in rows]


def expire_lease(admin: psycopg.Connection, asset_id: str) -> None:
    """Simulate a worker that died holding the job: its lease runs out."""
    admin.execute(
        "UPDATE ingest_jobs SET locked_until = now() - interval '1 second' WHERE asset_id = %s",
        (asset_id,),
    )


# --- delivery -------------------------------------------------------------------------------


def test_concurrent_workers_process_each_job_once(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    ids = [submit(app_db, blobs, owner) for _ in range(6)]
    barrier = threading.Barrier(3)

    def drain() -> None:
        worker = make_worker(worker_db, blobs)
        barrier.wait()
        while worker.run_once():
            pass

    threads = [threading.Thread(target=drain) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for asset_id in ids:
        record = asset(app_db, owner, asset_id)
        assert record is not None
        assert (record.status, record.width, record.height) == ("ready", 40, 20)
        assert job_row(admin, asset_id) == ("done", 1, None, False)
        assert ingest_audits(admin, asset_id) == ["ok"]  # processed exactly once
        assert blobs.stored.get(asset_id)
        with pytest.raises(SightGuardError):
            blobs.incoming.get(asset_id)  # raw upload cleaned up


def test_crashed_worker_lease_is_reclaimed_and_stale_claim_is_fenced(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    with worker_db.transaction() as conn:
        crashed = JobRepository(conn).claim(lease_seconds=60, max_attempts=3)
    assert crashed == Job(asset_id, owner, 1)
    assert not make_worker(worker_db, blobs).run_once()  # leased: nobody else may take it

    expire_lease(admin, asset_id)
    assert make_worker(worker_db, blobs).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "ready"
    assert job_row(admin, asset_id) == ("done", 2, None, False)
    # The "crashed" worker wakes up and tries to finish: its claim is stale and changes nothing.
    with worker_db.transaction() as conn:
        assert JobRepository(conn).finish(crashed, failed_with="internal") is False
        assert JobRepository(conn).retry(crashed, "internal", 0) is False
    assert job_row(admin, asset_id) == ("done", 2, None, False)


def test_transient_errors_back_off_then_reject(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    slow = make_worker(
        worker_db, blobs, IngestSettings(retry_base_seconds=60), preparer=unavailable
    )
    assert slow.run_once()
    assert job_row(admin, asset_id) == ("queued", 1, "unavailable", True)  # scheduled ahead
    assert not slow.run_once()  # not due yet
    admin.execute("UPDATE ingest_jobs SET run_after = now() WHERE asset_id = %s", (asset_id,))

    fast = make_worker(worker_db, blobs, preparer=unavailable)
    assert fast.run_once()  # attempt 2: retry
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "received"
    assert fast.run_once()  # attempt 3 = max_attempts: give up
    assert job_row(admin, asset_id) == ("failed", 3, "unavailable", False)
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("rejected", PROCESSING_FAILED)
    assert ingest_audits(admin, asset_id) == [PROCESSING_FAILED]
    assert not fast.run_once()
    with pytest.raises(SightGuardError):
        blobs.incoming.get(asset_id)  # raw upload deleted once the outcome is final


def test_permanent_error_rejects_without_retry(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner, b"\x89PNG\r\n\x1a\n" + bytes(32))
    assert make_worker(worker_db, blobs).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("rejected", "corrupt_image")
    assert job_row(admin, asset_id) == ("failed", 1, "corrupt_image", False)


def test_reaper_rejects_a_job_that_crashed_on_every_attempt(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    with request_scope() as request_id:
        asset_id = submit(app_db, blobs, owner)
    for _ in range(FAST.max_attempts):  # three claims, three "crashes"
        with worker_db.transaction() as conn:
            assert JobRepository(conn).claim(lease_seconds=60, max_attempts=3) is not None
        expire_lease(admin, asset_id)
    assert not make_worker(worker_db, blobs).run_once()  # reaped, not claimed a 4th time
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("rejected", PROCESSING_FAILED)
    assert job_row(admin, asset_id) == ("failed", 3, "lease_expired", False)
    assert ingest_audits(admin, asset_id) == [PROCESSING_FAILED]
    assert audit_request_ids(admin, asset_id) == [request_id]  # reaped outside any request
    with pytest.raises(SightGuardError):
        blobs.incoming.get(asset_id)


class DeletingSandbox(Sandbox):
    """Deletes the asset (as its owner would through the API) while the worker is decoding."""

    def __init__(self, app_db: Database, owner: str) -> None:
        super().__init__(LIMITS)
        self.app_db = app_db
        self.owner = owner

    def call[R](self, fn: Callable[[bytes, Limits], R], data: bytes) -> R:
        result = super().call(fn, data)
        with self.app_db.transaction() as conn:
            record = AssetRepository(conn).page(self.owner, 1, None)[0]
            assert AssetRepository(conn).delete(self.owner, record.id)
        return result


def test_delete_during_processing_leaves_nothing_behind(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    worker = make_worker(worker_db, blobs, sandbox=DeletingSandbox(app_db, owner))
    assert worker.run_once()
    assert asset(app_db, owner, asset_id) is None
    assert job_row(admin, asset_id) is None
    assert ingest_audits(admin, asset_id) == []
    for store in (blobs.stored, blobs.incoming):
        with pytest.raises(SightGuardError):
            store.get(asset_id)  # the PNG written mid-flight was removed by the worker


# --- injection scan (M4) --------------------------------------------------------------------


def test_clean_scan_makes_the_asset_ready_with_its_report(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    assert make_worker(worker_db, blobs).run_once()
    with app_db.transaction() as conn:
        report = ScanReportRepository(conn).get(owner, asset_id)
    assert report is not None
    assert (report.verdict, report.findings) == (Verdict.CLEAN, ())


def index_row(admin: psycopg.Connection, asset_id: str) -> tuple[object, ...] | None:
    return admin.execute(
        "SELECT embedding_model, embedding IS NOT NULL, ocr_text FROM search_index "
        "WHERE asset_id = %s",
        (asset_id,),
    ).fetchone()


def test_a_clean_asset_is_indexed_with_its_vector_and_text(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner, text_png((200, 0, 0), "Quarterly roadmap"))
    assert make_worker(worker_db, blobs).run_once()
    assert index_row(admin, asset_id) == ("fake-colour", True, "Quarterly roadmap")


def test_without_an_embedder_a_clean_asset_is_indexed_for_keywords_only(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner, text_png((0, 0, 200), "roadmap"))
    assert make_worker(worker_db, blobs, preparer=preparers.clean_without_embedder).run_once()
    assert index_row(admin, asset_id) == (None, False, "roadmap")


def test_suspicious_image_is_quarantined_stored_and_reported(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    assert make_worker(worker_db, blobs, preparer=preparers.suspicious).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("quarantined", INJECTION_SUSPECTED)
    assert job_row(admin, asset_id) == ("done", 1, None, False)
    assert ingest_audits(admin, asset_id) == ["quarantined"]
    with app_db.transaction() as conn:
        report = ScanReportRepository(conn).get(owner, asset_id)
    assert report is not None
    assert (report.verdict, report.findings) == (Verdict.QUARANTINED, (preparers.SUSPICIOUS,))
    assert blobs.stored.get(asset_id)  # kept for review
    assert index_row(admin, asset_id) is None  # never searchable (SR-22)
    with pytest.raises(SightGuardError):
        blobs.incoming.get(asset_id)


def crashing_scanner(data: bytes, limits: Limits) -> Prepared:
    """Simulates the OCR engine dying (module level: must pickle)."""
    raise MemoryError


def test_a_failing_scanner_never_lets_an_asset_through(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    worker = make_worker(worker_db, blobs, preparer=crashing_scanner)
    while worker.run_once():
        pass
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("rejected", PROCESSING_FAILED)  # fail closed
    with app_db.transaction() as conn:
        assert ScanReportRepository(conn).get(owner, asset_id) is None


def test_ingest_log_has_the_risk_score_but_never_the_text(
    app_db: Database,
    worker_db: Database,
    blobs: AssetBlobs,
    owner: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    submit(app_db, blobs, owner)
    with caplog.at_level("INFO"):
        assert make_worker(worker_db, blobs, preparer=preparers.suspicious).run_once()
    lines = [JsonFormatter().format(r) for r in caplog.records]
    assert any('"risk_score": 0.9' in line for line in lines)
    assert not any(preparers.SUSPICIOUS.excerpt in line for line in lines)


def test_worker_refuses_to_start_without_verified_models(
    pg: PgUrls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "SIGHTGUARD_DATABASE_URL": pg.worker,
        "SIGHTGUARD_BLOB_DIR": str(tmp_path),
        "SIGHTGUARD_SCAN__CLASSIFIER": "deberta",
        "SIGHTGUARD_SCAN__MODEL_DIR": str(tmp_path),  # empty: the pinned files are missing
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("sightguard.ingest.configure_logging", lambda: None)
    monkeypatch.setattr("sightguard.ingest.signal.signal", lambda *_: None)  # keep pytest's
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 1


# --- lifecycle ------------------------------------------------------------------------------


def test_run_stops_gracefully(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)
    stop = threading.Event()
    thread = threading.Thread(target=make_worker(worker_db, blobs).run, args=(stop,))
    thread.start()
    for _ in range(200):
        record = asset(app_db, owner, asset_id)
        if record is not None and record.status == "ready":
            break
        threading.Event().wait(0.05)
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "ready"


def test_run_survives_a_database_outage(pg: PgUrls, blobs: AssetBlobs) -> None:
    db = Database(pg.worker, pool_size=1)
    db.open()
    db.close()  # every transaction now raises SightGuardError(UNAVAILABLE)
    stop = threading.Event()
    thread = threading.Thread(target=make_worker(db, blobs).run, args=(stop,))
    thread.start()
    threading.Event().wait(0.2)
    assert thread.is_alive()  # logged and retried, not crashed
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_worker_settings_refuse_a_lease_shorter_than_a_job(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="lease_seconds"):
        WorkerSettings(
            database_url=SecretStr("postgresql://x"),
            blob_dir=tmp_path,
            limits=WorkerLimits(wall_seconds=30.0, queue_seconds=5.0),
            ingest=IngestSettings(lease_seconds=30),
        )


# --- rescan (M14) ---------------------------------------------------------------------------


def quarantined(
    app_db: Database,
    worker_db: Database,
    blobs: AssetBlobs,
    owner: str,
    preparer: Preparer = preparers.suspicious,
) -> str:
    asset_id = submit(app_db, blobs, owner, text_png((0, 120, 0), "roadmap"))
    assert make_worker(worker_db, blobs, preparer=preparer).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "quarantined"
    return asset_id


def queue_rescan(admin: psycopg.Connection, asset_id: str) -> bool:
    with admin.transaction():
        return JobRepository(admin).queue_rescan(asset_id)


def rescan_audits(admin: psycopg.Connection, asset_id: str) -> list[str]:
    rows = admin.execute(
        "SELECT outcome FROM audit_events WHERE action = 'asset.rescan' AND asset_id = %s "
        "AND transport = 'worker' ORDER BY ts, id",
        (asset_id,),
    ).fetchall()
    return [outcome for (outcome,) in rows]


def history(admin: psycopg.Connection, asset_id: str) -> list[tuple[object, ...]]:
    return admin.execute(
        "SELECT verdict, risk_score, scanner_version FROM scan_report_history "
        "WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()


def request_review(app_db: Database, owner: str, asset_id: str) -> None:
    with app_db.transaction() as conn:
        assert ReviewRepository(conn).request(owner, asset_id) is not None


def test_a_clean_rescan_releases_indexes_and_keeps_the_old_report(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    stored = blobs.stored.get(asset_id)
    request_review(app_db, owner, asset_id)
    assert queue_rescan(admin, asset_id)
    assert make_worker(worker_db, blobs).run_once()

    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason, record.width) == ("ready", None, 40)
    with app_db.transaction() as conn:
        report = ScanReportRepository(conn).get(owner, asset_id)
        assert ReviewRepository(conn).requested_at(owner, asset_id) is None  # answered
    assert report is not None
    assert (report.verdict, report.findings) == (Verdict.CLEAN, ())
    assert history(admin, asset_id) == [("quarantined", 0.9, preparers.VERSION)]
    assert index_row(admin, asset_id) is not None  # searchable now
    assert blobs.stored.get(asset_id) == stored  # the same PNG: not rewritten
    assert job_row(admin, asset_id) == ("done", 1, None, False)
    assert rescan_audits(admin, asset_id) == ["released"]
    assert ingest_audits(admin, asset_id) == ["quarantined"]


def test_a_rescan_reads_a_stored_png_larger_than_the_upload_limit(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    """A phone JPEG is stored as a PNG several times its size (26 MB in production): the rescan
    decodes our own stored PNG, so the upload byte limit must not apply; the pixel limits do."""
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    small = replace(LIMITS, max_bytes=len(blobs.stored.get(asset_id)) - 1)
    assert queue_rescan(admin, asset_id)
    assert make_worker(worker_db, blobs, sandbox=Sandbox(small)).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "ready"
    assert rescan_audits(admin, asset_id) == ["released"]


def test_a_rescan_that_still_finds_injection_keeps_it_quarantined(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    assert make_worker(worker_db, blobs, preparer=preparers.suspicious).run_once()
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("quarantined", INJECTION_SUSPECTED)
    assert len(history(admin, asset_id)) == 1
    assert index_row(admin, asset_id) is None
    assert rescan_audits(admin, asset_id) == ["quarantined"]


def test_metadata_findings_carry_over_because_the_upload_is_gone(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner, preparers.suspicious_metadata)
    assert queue_rescan(admin, asset_id)
    assert make_worker(worker_db, blobs).run_once()  # the pixels alone are clean
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "quarantined"
    with app_db.transaction() as conn:
        report = ScanReportRepository(conn).get(owner, asset_id)
    assert report is not None
    assert (report.verdict, report.risk_score) == (Verdict.QUARANTINED, 0.6)
    assert report.findings == (preparers.IN_METADATA,)
    assert index_row(admin, asset_id) is None


def test_a_failed_rescan_never_rejects_or_deletes_the_asset(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    settings = IngestSettings(poll_seconds=0.05, retry_base_seconds=0.0, max_attempts=2)
    worker = make_worker(worker_db, blobs, settings, preparer=unavailable)
    while worker.run_once():
        pass
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason) == ("quarantined", INJECTION_SUSPECTED)
    assert blobs.stored.get(asset_id)  # the only copy survives
    assert job_row(admin, asset_id) == ("failed", 2, "unavailable", False)
    assert rescan_audits(admin, asset_id) == [PROCESSING_FAILED]
    assert history(admin, asset_id) == []  # the report was not replaced
    assert queue_rescan(admin, asset_id)  # a failed rescan can be queued again


def test_a_rescan_that_crashes_every_time_is_reaped_without_losing_the_asset(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    with worker_db.transaction() as conn:
        crashed = JobRepository(conn).claim(lease_seconds=60, max_attempts=1)
    assert crashed == Job(asset_id, owner, 1, kind="rescan")
    expire_lease(admin, asset_id)
    settings = IngestSettings(poll_seconds=0.05, retry_base_seconds=0.0, max_attempts=1)
    assert not make_worker(worker_db, blobs, settings).run_once()  # reaped, nothing to claim
    record = asset(app_db, owner, asset_id)
    assert record is not None
    assert record.status == "quarantined"
    assert blobs.stored.get(asset_id)
    assert job_row(admin, asset_id) == ("failed", 1, "lease_expired", False)
    assert rescan_audits(admin, asset_id) == [PROCESSING_FAILED]


def test_only_a_quarantined_asset_with_a_finished_job_is_queued(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    held = quarantined(app_db, worker_db, blobs, owner)
    ready = submit(app_db, blobs, owner)
    assert make_worker(worker_db, blobs).run_once()
    waiting = submit(app_db, blobs, owner)  # still queued for ingest
    assert not queue_rescan(admin, ready)
    assert not queue_rescan(admin, waiting)
    assert not queue_rescan(admin, new_ulid())
    with admin.transaction():
        queued = [asset_id for asset_id, _ in JobRepository(admin).queue_all_rescans()]
    assert held in queued
    assert not {ready, waiting} & set(queued)
    assert not queue_rescan(admin, held)  # already queued: left alone
    assert job_row(admin, waiting) == ("queued", 0, None, False)


def test_a_deleted_asset_during_its_rescan_leaves_nothing_behind(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    with worker_db.transaction() as conn:
        job = JobRepository(conn).claim(lease_seconds=60, max_attempts=3)
    assert job is not None
    with app_db.transaction() as conn:
        assert AssetRepository(conn).delete(owner, asset_id)
    outcome, _ = make_worker(worker_db, blobs)._rescan(job)
    assert outcome == "lost"
    with pytest.raises(SightGuardError):
        blobs.stored.get(asset_id)


def test_a_rescan_rolls_back_if_the_report_is_missing(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    admin.execute("DELETE FROM scan_reports WHERE asset_id = %s", (asset_id,))  # broken invariant
    with pytest.raises(SightGuardError) as caught:
        make_worker(worker_db, blobs).run_once()
    assert caught.value.code is ErrorCode.INTERNAL
    assert job_row(admin, asset_id) == ("running", 1, None, False)  # left for the lease/reaper
    assert rescan_audits(admin, asset_id) == []


def test_a_clean_rescan_rolls_back_if_the_asset_left_quarantine(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)
    assert queue_rescan(admin, asset_id)
    admin.execute(
        "UPDATE assets SET status = 'rejected', status_reason = 'x' WHERE id = %s", (asset_id,)
    )
    with pytest.raises(SightGuardError) as caught:
        make_worker(worker_db, blobs).run_once()
    assert caught.value.code is ErrorCode.CONFLICT
    assert history(admin, asset_id) == []  # the report replacement was rolled back too
    assert index_row(admin, asset_id) is None


def test_a_report_is_replaced_only_during_a_running_rescan(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = quarantined(app_db, worker_db, blobs, owner)  # quarantined, but no rescan queued
    report = preparers.clean(unique_png(), LIMITS).report
    with pytest.raises(errors.InsufficientPrivilege), worker_db.transaction() as conn:
        ScanReportRepository(conn).replace(owner, asset_id, report)
    assert queue_rescan(admin, asset_id)  # queued is not enough either: it must be claimed
    with pytest.raises(errors.InsufficientPrivilege), worker_db.transaction() as conn:
        ScanReportRepository(conn).replace(owner, asset_id, report)
    assert history(admin, asset_id) == []


def test_replacing_a_report_needs_one_to_replace(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = submit(app_db, blobs, owner)  # not scanned yet
    admin.execute(
        "UPDATE ingest_jobs SET kind = 'rescan', state = 'running', "
        "locked_until = now() + interval '1 minute' WHERE asset_id = %s",
        (asset_id,),
    )
    report = preparers.suspicious(unique_png(), LIMITS).report
    with pytest.raises(errors.NoDataFound), worker_db.transaction() as conn:
        ScanReportRepository(conn).replace(owner, asset_id, report)


# --- least privilege ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE assets SET owner_id = owner_id",
        "UPDATE assets SET sha256 = sha256",
        "INSERT INTO assets (id, owner_id, sha256, source_format) VALUES "
        "('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV', repeat('a', 64), 'png')",
        "DELETE FROM assets",
        "SELECT * FROM api_keys",
        "SELECT * FROM audit_events",
        "INSERT INTO ingest_jobs (asset_id) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV')",
        "DELETE FROM ingest_jobs",
        "INSERT INTO owners (id, name) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', 'evil')",
        "CREATE TABLE sneaky (id int)",
        "UPDATE scan_reports SET verdict = 'clean'",  # replaced only via replace_scan_report
        "DELETE FROM scan_reports",
        "SELECT * FROM scan_report_history",  # history: written by the function only
        "DELETE FROM scan_report_history",
        "UPDATE ingest_jobs SET kind = 'rescan'",  # only the operator queues rescans
        "INSERT INTO review_requests (asset_id, owner_id) VALUES "
        "('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV')",
        "SELECT * FROM search_index",  # write-only: the worker never reads vectors back
        "UPDATE search_index SET ocr_text = ''",
        "DELETE FROM search_index",
    ],
)
def test_worker_role_is_least_privilege(worker_db: Database, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege), worker_db.transaction() as conn:
        conn.execute(statement.encode())


# --- correlation (M9) -----------------------------------------------------------------------


def audit_request_ids(admin: psycopg.Connection, asset_id: str) -> list[str | None]:
    rows = admin.execute(
        "SELECT request_id FROM audit_events WHERE asset_id = %s AND transport = 'worker'",
        (asset_id,),
    ).fetchall()
    return [request_id for (request_id,) in rows]


@dataclass(frozen=True)
class Queue:
    """Both ends of the queue: the API's connection and the worker's."""

    app_db: Database
    worker_db: Database
    blobs: AssetBlobs
    owner: str
    admin: psycopg.Connection

    def submit(self) -> str:
        return submit(self.app_db, self.blobs, self.owner)

    def work(self, settings: IngestSettings = FAST, preparer: Preparer = preparers.clean) -> bool:
        return make_worker(self.worker_db, self.blobs, settings, preparer).run_once()


@pytest.fixture
def queue(
    app_db: Database, worker_db: Database, blobs: AssetBlobs, owner: str, admin: psycopg.Connection
) -> Queue:
    return Queue(app_db, worker_db, blobs, owner, admin)


def test_the_upload_request_follows_its_job_into_the_worker(
    queue: Queue, spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture
) -> None:
    with request_scope() as request_id, span("upload") as upload:
        asset_id = queue.submit()
    with caplog.at_level("INFO"):
        assert queue.work()

    job = named(spans.get_finished_spans(), "ingest.job")
    assert job.kind is SpanKind.CONSUMER
    assert job.parent is None  # a new trace: the upload's span ended long ago
    assert job.context.trace_id != upload.get_span_context().trace_id
    uploaded = upload.get_span_context()
    linked = [(link.context.trace_id, link.context.span_id) for link in job.links]
    assert linked == [(uploaded.trace_id, uploaded.span_id)]
    assert job.attributes is not None
    assert job.attributes["sightguard.outcome"] == "ok"
    assert job.status.status_code is not StatusCode.ERROR
    assert audit_request_ids(queue.admin, asset_id) == [request_id]
    logged = [json.loads(JsonFormatter().format(r)) for r in caplog.records]
    (ingest,) = [r for r in logged if r["event"] == "ingest"]
    assert ingest["request_id"] == request_id
    assert ingest["trace_id"] == format(job.context.trace_id, "032x")


def test_a_job_queued_outside_a_request_gets_its_own_request_id(
    queue: Queue, spans: InMemorySpanExporter
) -> None:
    asset_id = queue.submit()  # e.g. queued before M9
    assert queue.admin.execute(
        "SELECT request_id, traceparent FROM ingest_jobs WHERE asset_id = %s", (asset_id,)
    ).fetchone() == (None, None)
    assert queue.work()
    (request_id,) = audit_request_ids(queue.admin, asset_id)
    assert request_id is not None
    assert is_ulid(request_id)
    assert named(spans.get_finished_spans(), "ingest.job").links == ()


def test_a_failed_job_is_an_error_span_and_counted(
    queue: Queue, spans: InMemorySpanExporter
) -> None:
    def count() -> float:
        labels = {"outcome": PROCESSING_FAILED}
        return REGISTRY.get_sample_value("sightguard_ingest_jobs_total", labels) or 0.0

    before = count()
    queue.submit()
    assert queue.work(FAST.model_copy(update={"max_attempts": 1}), unavailable)
    job = named(spans.get_finished_spans(), "ingest.job")
    assert job.status.status_code is StatusCode.ERROR
    assert job.attributes is not None
    assert job.attributes["sightguard.error_code"] == PROCESSING_FAILED
    assert count() == before + 1


def test_queue_rows_refuse_forged_correlation_values(queue: Queue) -> None:
    asset_id = queue.submit()
    for column, value in (("request_id", "forged"), ("traceparent", "00-zz")):
        with pytest.raises(errors.CheckViolation):
            queue.admin.execute(
                sql.SQL("UPDATE ingest_jobs SET {} = %s WHERE asset_id = %s").format(
                    sql.Identifier(column)
                ),
                (value, asset_id),
            )


def test_sandbox_stages_are_replayed_into_the_job_trace(
    queue: Queue, spans: InMemorySpanExporter
) -> None:
    asset_id = queue.submit()
    while queue.work(preparer=preparers.timed):  # earlier tests may have left jobs queued
        pass
    finished = spans.get_finished_spans()
    (job,) = [
        s
        for s in finished
        if s.name == "ingest.job" and (s.attributes or {}).get("sightguard.asset_id") == asset_id
    ]
    children = {s.name: s for s in finished if s.parent == job.context}
    assert set(children) == {"sandbox.run", "ingest.decode", "ingest.scan"}
    scan = children["ingest.scan"]
    (ocr,) = [s for s in finished if s.parent == scan.context]
    assert ocr.name == "ingest.scan.ocr.native"
    assert scan.start_time is not None
    assert ocr.start_time is not None
    assert scan.start_time <= ocr.start_time


# --- retention of expired sign-in credentials (M11 housekeeping) -----------------------------


def credentials(admin: psycopg.Connection, expires_in: str) -> tuple[str, str]:
    """A login token and a session that expire ``expires_in`` from now (negative: expired)."""
    owner_id = OwnerRepository(admin).ensure(f"p-{new_ulid().lower()}")
    user_id, session_id, token = new_ulid(), new_ulid(), secrets.token_hex(32)
    email = f"{user_id.lower()}@example.com"
    admin.execute(
        "INSERT INTO users (id, owner_id, email) VALUES (%s, %s, %s)", (user_id, owner_id, email)
    )
    admin.execute(
        "INSERT INTO login_tokens (token_hash, email, expires_at) "
        "VALUES (%s, %s, now() + %s::interval)",
        (token, email, expires_in),
    )
    admin.execute(
        "INSERT INTO sessions (id, user_id, secret_hash, expires_at) "
        "VALUES (%s, %s, %s, now() + %s::interval)",
        (session_id, user_id, secrets.token_hex(32), expires_in),
    )
    return token, session_id


def credentials_left(admin: psycopg.Connection, token: str, session_id: str) -> tuple[bool, bool]:
    tokens = admin.execute("SELECT 1 FROM login_tokens WHERE token_hash = %s", (token,))
    sessions = admin.execute("SELECT 1 FROM sessions WHERE id = %s", (session_id,))
    return tokens.fetchone() is not None, sessions.fetchone() is not None


def test_worker_purges_expired_tokens_and_sessions_and_keeps_live_ones(
    worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection
) -> None:
    expired = credentials(admin, "-1 minute")
    live = credentials(admin, "1 hour")
    assert not make_worker(worker_db, blobs).run_once()
    assert credentials_left(admin, *expired) == (False, False)
    assert credentials_left(admin, *live) == (True, True)


def test_purge_runs_at_most_once_per_interval(
    worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection
) -> None:
    worker = make_worker(worker_db, blobs, IngestSettings(purge_interval_seconds=3600))
    worker.run_once()  # the first pass purges at once
    later = credentials(admin, "-1 minute")
    worker.run_once()
    assert credentials_left(admin, *later) == (True, True)  # not again within the hour


def test_purge_can_be_turned_off(
    worker_db: Database, blobs: AssetBlobs, admin: psycopg.Connection
) -> None:
    expired = credentials(admin, "-1 minute")
    make_worker(worker_db, blobs, IngestSettings(purge_interval_seconds=0)).run_once()
    assert credentials_left(admin, *expired) == (True, True)


@pytest.mark.parametrize(
    "statement",
    [
        # The worker may find expired rows and delete them, nothing else: never read a hash or
        # an email, never extend or plant a session.
        "SELECT secret_hash FROM sessions",
        "SELECT user_id FROM sessions",
        "SELECT token_hash FROM login_tokens",
        "SELECT email FROM login_tokens",
        "SELECT email FROM users",
        "UPDATE sessions SET expires_at = now() + interval '1 year'",
        "UPDATE login_tokens SET used_at = NULL",
        "INSERT INTO sessions (id, user_id, secret_hash, expires_at) VALUES "
        "('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV', repeat('0', 64), now())",
        "DELETE FROM users",
    ],
)
def test_worker_role_cannot_read_or_forge_credentials(worker_db: Database, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege), worker_db.transaction() as conn:
        conn.execute(statement)
