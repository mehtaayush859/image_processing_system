"""Retention (M13b): the worker deletes stale access requests and old audit events, and the
database keeps the last 30 days of audit evidence whatever the caller asks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from pydantic import ValidationError

from sightguard.config import IngestSettings
from sightguard.ids import new_ulid
from sightguard.imaging import Limits
from sightguard.ingest import IngestWorker
from sightguard.sandbox import Sandbox
from sightguard.storage.access import purge_audit_events
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from tests import preparers
from tests.conftest import PgUrls


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@pytest.fixture
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=2)
    db.open()
    yield db
    db.close()


def run_retention(db: Database, tmp_path: Path, **settings: object) -> None:
    worker = IngestWorker(
        db,
        AssetBlobs.local(tmp_path),
        Sandbox(Limits()),
        IngestSettings(**settings),  # type: ignore[arg-type]
        preparers.clean,
        threshold=preparers.THRESHOLD,
    )
    worker.run_once()


def request(admin: psycopg.Connection, age: str) -> str:
    email = f"r-{new_ulid().lower()}@example.com"
    admin.execute(
        "INSERT INTO access_requests (email, first_requested_at, last_requested_at) "
        "VALUES (%s, now() - %s::interval, now() - %s::interval)",
        (email, age, age),
    )
    return email


def audit_row(admin: psycopg.Connection, age: str) -> str:
    row_id = new_ulid()
    admin.execute(
        "INSERT INTO audit_events (id, ts, action, outcome, transport) "
        "VALUES (%s, now() - %s::interval, 'test.retention', 'ok', 'cli')",
        (row_id, age),
    )
    return row_id


def present(admin: psycopg.Connection, query: str, value: str) -> bool:
    return admin.execute(query, (value,)).fetchone() is not None


def test_stale_requests_go_and_recent_ones_stay(
    worker_db: Database, admin: psycopg.Connection, tmp_path: Path
) -> None:
    stale, recent = request(admin, "31 days"), request(admin, "29 days")
    run_retention(worker_db, tmp_path, access_request_days=30)
    query = "SELECT 1 FROM access_requests WHERE email = %s"
    assert not present(admin, query, stale)
    assert present(admin, query, recent)


def test_old_audit_events_go_and_recent_ones_stay(
    worker_db: Database, admin: psycopg.Connection, tmp_path: Path
) -> None:
    old, recent = audit_row(admin, "400 days"), audit_row(admin, "300 days")
    run_retention(worker_db, tmp_path, audit_retention_days=365)
    query = "SELECT 1 FROM audit_events WHERE id = %s"
    assert not present(admin, query, old)
    assert present(admin, query, recent)


def test_zero_keeps_audit_events_forever(
    worker_db: Database, admin: psycopg.Connection, tmp_path: Path
) -> None:
    old = audit_row(admin, "4000 days")
    run_retention(worker_db, tmp_path, audit_retention_days=0)
    assert present(admin, "SELECT 1 FROM audit_events WHERE id = %s", old)


@pytest.mark.parametrize("days", [1, 29])
def test_settings_refuse_a_window_under_30_days(days: int) -> None:
    with pytest.raises(ValidationError, match="at least 30"):
        IngestSettings(audit_retention_days=days)


@pytest.mark.parametrize("days", [0, 29, -5])
def test_the_database_refuses_a_window_under_30_days(worker_db: Database, days: int) -> None:
    with pytest.raises(psycopg.errors.InvalidParameterValue), worker_db.transaction() as conn:
        purge_audit_events(conn, days)


def test_the_audit_log_stays_append_only_outside_the_purge(admin: psycopg.Connection) -> None:
    """Without the function's flag even the table owner cannot delete; with it, still no update."""
    old = audit_row(admin, "400 days")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        admin.execute("DELETE FROM audit_events WHERE id = %s", (old,))
    with admin.transaction():
        admin.execute("SELECT set_config('sightguard.audit_purge', 'on', true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), admin.transaction():
            admin.execute("UPDATE audit_events SET outcome = 'forged' WHERE id = %s", (old,))


def test_setting_the_flag_by_hand_gives_the_app_nothing(
    pg: PgUrls, admin: psycopg.Connection
) -> None:
    old = audit_row(admin, "400 days")
    with psycopg.connect(pg.app) as conn:
        conn.execute("SELECT set_config('sightguard.audit_purge', 'on', false)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM audit_events WHERE id = %s", (old,))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT email FROM access_requests",
        "DELETE FROM audit_events",
        "INSERT INTO invites (email) VALUES ('w@example.com')",
    ],
)
def test_the_worker_role_cannot_read_addresses_or_touch_audit_rows(
    worker_db: Database, statement: str
) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), worker_db.transaction() as conn:
        conn.execute(statement)
