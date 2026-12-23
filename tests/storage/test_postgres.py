"""Integration tests on real Postgres: migrations, least-privilege roles, append-only audit,
owner-scoped repositories (AB7), idempotent create and the per-owner quota."""

from __future__ import annotations

import secrets
import threading
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors

from sightguard.auth import Scope, generate_key
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.storage.db import Database
from sightguard.storage.migrate import MigrationError, check_current, load_migrations, migrate
from sightguard.storage.repositories import (
    AssetRepository,
    AuditEvent,
    AuditRepository,
    KeyRepository,
    NewAsset,
    OwnerRepository,
    ReadyAsset,
    ScanReportRepository,
)
from sightguard.telemetry.context import request_scope
from tests.conftest import PgUrls

PEPPER = "p" * 32


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.app, pool_size=4)
    db.open()
    yield db
    db.close()


def new_owner(admin: psycopg.Connection) -> str:
    return OwnerRepository(admin).ensure(f"owner-{new_ulid().lower()}")


def new_asset(**overrides: object) -> NewAsset:
    fields: dict[str, object] = {
        "id": new_ulid(),
        "sha256": secrets.token_hex(32),
        "source_format": "png",
    }
    fields.update(overrides)
    return NewAsset(**fields)  # type: ignore[arg-type]


# --- migrations -----------------------------------------------------------------------------


def test_migrations_are_idempotent_and_current(pg: PgUrls, admin: psycopg.Connection) -> None:
    assert migrate(admin) == []  # the fixture already applied everything
    check_current(admin)
    with psycopg.connect(pg.app) as conn:
        check_current(conn)  # the app role can read the version table


def test_edited_migration_is_refused(admin: psycopg.Connection) -> None:
    version = load_migrations()[0].version
    with admin.transaction():
        admin.execute("UPDATE schema_migrations SET checksum = 'x' WHERE version = %s", (version,))
        with pytest.raises(MigrationError, match="changed after it was applied"):
            migrate(admin)
        raise_rollback(admin)


def test_unknown_newer_schema_is_refused(admin: psycopg.Connection) -> None:
    with admin.transaction():
        admin.execute(
            "INSERT INTO schema_migrations (version, name, checksum) VALUES (999, 'future', 'x')"
        )
        with pytest.raises(MigrationError, match="unknown migrations"):
            migrate(admin)
        with pytest.raises(MigrationError, match="schema is at 999"):
            check_current(admin)
        raise_rollback(admin)


def test_empty_database_is_behind(pg: PgUrls, admin: psycopg.Connection) -> None:
    admin.execute("CREATE SCHEMA empty_check")
    try:
        admin.execute("SET search_path TO empty_check")
        with pytest.raises(MigrationError, match="schema is at 0"):
            check_current(admin)
    finally:
        admin.execute("RESET search_path")
        admin.execute("DROP SCHEMA empty_check")


def raise_rollback(conn: psycopg.Connection) -> None:
    raise psycopg.Rollback  # undo the test's tampering


# --- least privilege and append-only audit --------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        # M10 lets the app sign people up (INSERT owners, users, api_keys) and revoke keys
        # (UPDATE api_keys.revoked_at only); everything else about keys and accounts stays fixed:
        "UPDATE api_keys SET scopes = '{admin}'",
        "UPDATE api_keys SET owner_id = owner_id",
        "UPDATE api_keys SET expires_at = NULL",
        "DELETE FROM api_keys",
        "UPDATE owners SET name = 'x'",
        "DELETE FROM owners",
        "UPDATE users SET email = 'x@example.com'",
        "UPDATE users SET disabled_at = NULL",  # only an operator may re-enable an account
        "DELETE FROM users",
        "UPDATE login_tokens SET expires_at = now() + interval '1 year'",
        "DELETE FROM login_tokens",
        "UPDATE sessions SET expires_at = now() + interval '1 year'",
        "UPDATE assets SET owner_id = owner_id",
        "UPDATE assets SET status = 'ready'",  # only the worker may (M4: quarantine bypass)
        "SELECT * FROM ingest_jobs",
        "UPDATE ingest_jobs SET state = 'done'",
        "SELECT * FROM audit_events",
        "UPDATE audit_events SET outcome = 'ok'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
        "DROP TABLE assets",
        "CREATE TABLE sneaky (id int)",
        "INSERT INTO scan_reports (asset_id, owner_id, risk_score, verdict, findings, "
        "scanner_version) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV', "
        "0, 'clean', '[]', 'x')",  # a forged clean report would bypass the scan gate
        "UPDATE scan_reports SET verdict = 'clean'",
        "DELETE FROM scan_reports",
        "INSERT INTO search_index (asset_id, owner_id) VALUES "
        "('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV')",  # planting search results
        "UPDATE search_index SET ocr_text = ''",
        "DELETE FROM search_index",
        # M12: runs move through their states, but keep their owner, birth date and history.
        "UPDATE agent_runs SET owner_id = owner_id",
        "UPDATE agent_runs SET created_at = now()",
        "DELETE FROM agent_runs",
        # M14: only the operator queues rescans; only the worker replaces reports.
        "INSERT INTO ingest_jobs (asset_id, kind) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', 'rescan')",
        "SELECT replace_scan_report('01ARZ3NDEKTSV4RRFFQ69G5FAV', '01ARZ3NDEKTSV4RRFFQ69G5FAV', "
        "0, 'clean', '[]', 'x')",
        "SELECT * FROM scan_report_history",
        "DELETE FROM review_requests",
        "UPDATE review_requests SET requested_at = now()",
    ],
)
def test_app_role_is_least_privilege(app_db: Database, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege), app_db.transaction() as conn:
        conn.execute(statement.encode())


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_events SET outcome = 'ok'", "DELETE FROM audit_events", "TRUNCATE audit_events"],
)
def test_audit_log_is_append_only_even_for_the_owner(
    app_db: Database, admin: psycopg.Connection, statement: str
) -> None:
    with app_db.transaction() as conn:
        AuditRepository(conn).insert(AuditEvent("test.event", "ok", "cli"))
    with pytest.raises(errors.InsufficientPrivilege, match="append-only"):
        admin.execute(statement.encode())


def test_audit_insert_round_trip(app_db: Database, admin: psycopg.Connection) -> None:
    with request_scope():  # the event takes the current request ID (M9)
        event = AuditEvent(
            "asset.read", "not_found", "rest", "abcdefabcdef", new_ulid(), new_ulid(), "::1"
        )
    assert event.request_id is not None
    with app_db.transaction() as conn:
        event_id = AuditRepository(conn).insert(event)
    row = admin.execute(
        "SELECT action, outcome, transport, key_id, owner_id, asset_id, host(client_ip), "
        "request_id FROM audit_events WHERE id = %s",
        (event_id,),
    ).fetchone()
    assert row == (
        event.action,
        event.outcome,
        event.transport,
        event.key_id,
        event.owner_id,
        event.asset_id,
        "::1",
        event.request_id,
    )


def test_audit_request_id_must_be_a_ulid(app_db: Database) -> None:
    with pytest.raises(errors.CheckViolation), app_db.transaction() as conn:
        AuditRepository(conn).insert(AuditEvent("test.event", "ok", "cli", request_id="forged"))


# --- keys -----------------------------------------------------------------------------------


def test_every_scope_in_code_is_allowed_by_the_database(admin: psycopg.Connection) -> None:
    """The api_keys CHECK lists the scopes; a scope added in code needs a migration too."""
    _, record = generate_key(PEPPER, set(Scope), owner_id=new_owner(admin))
    KeyRepository(admin).insert(record)


def test_key_insert_find_revoke(app_db: Database, admin: psycopg.Connection) -> None:
    owner = new_owner(admin)
    _, record = generate_key(PEPPER, {Scope.ASSETS_READ, Scope.TRANSFORM}, owner_id=owner)
    KeyRepository(admin).insert(record)
    with app_db.transaction() as conn:
        assert KeyRepository(conn).find(record.id) == record
        assert KeyRepository(conn).find("000000000000") is None
    assert KeyRepository(admin).revoke(record.id) == owner
    assert KeyRepository(admin).revoke(record.id) is None  # already revoked
    with app_db.transaction() as conn:
        found = KeyRepository(conn).find(record.id)
    assert found is not None
    assert found.revoked_at is not None


def test_owner_ensure_is_stable(admin: psycopg.Connection) -> None:
    repo = OwnerRepository(admin)
    assert repo.ensure("same-name") == repo.ensure("same-name")


@pytest.mark.parametrize("name", ["", "Upper", "has space", "../x", "a" * 65])
def test_owner_names_are_constrained(admin: psycopg.Connection, name: str) -> None:
    with pytest.raises(errors.CheckViolation):
        OwnerRepository(admin).ensure(name)


# --- assets: tenant isolation (AB7) ---------------------------------------------------------


def test_owner_filter_on_every_asset_query(app_db: Database, admin: psycopg.Connection) -> None:
    alice, bob = new_owner(admin), new_owner(admin)
    with app_db.transaction() as conn:
        assets = AssetRepository(conn)
        created, fresh = assets.create(alice, new_asset(), max_assets=10)
        assert fresh
        assert created.owner_id == alice
        assert created.status == "received"
        assert assets.get(alice, created.id) == created
        # Bob, holding Alice's ID, sees nothing and cannot delete it.
        assert assets.get(bob, created.id) is None
        assert assets.page(bob, 10, None) == []
        assert assets.delete(bob, created.id) is False
        assert assets.get(alice, created.id) == created
        assert assets.delete(alice, created.id) is True
        assert assets.get(alice, created.id) is None


def test_pages_are_newest_first_with_keyset_cursor(
    app_db: Database, admin: psycopg.Connection
) -> None:
    owner = new_owner(admin)
    with app_db.transaction() as conn:
        assets = AssetRepository(conn)
        ids = [assets.create(owner, new_asset(), max_assets=10)[0].id for _ in range(5)]
        first = assets.page(owner, 2, None)
        second = assets.page(owner, 2, first[-1].id)
        rest = assets.page(owner, 2, second[-1].id)
    newest_first = sorted(ids, reverse=True)
    assert [a.id for a in first + second + rest] == newest_first


def test_quota_is_enforced(app_db: Database, admin: psycopg.Connection) -> None:
    owner = new_owner(admin)
    with app_db.transaction() as conn:
        AssetRepository(conn).create(owner, new_asset(), max_assets=1)
    with pytest.raises(SightGuardError) as exc, app_db.transaction() as conn:
        AssetRepository(conn).create(owner, new_asset(), max_assets=1)
    assert exc.value.code is ErrorCode.QUOTA_EXCEEDED


def test_quota_holds_under_concurrent_uploads(app_db: Database, admin: psycopg.Connection) -> None:
    owner = new_owner(admin)
    outcomes: list[str] = []
    barrier = threading.Barrier(4)

    def upload() -> None:
        barrier.wait()
        try:
            with app_db.transaction() as conn:
                AssetRepository(conn).create(owner, new_asset(), max_assets=2)
            outcomes.append("ok")
        except SightGuardError as err:
            outcomes.append(err.code)

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["ok", "ok", ErrorCode.QUOTA_EXCEEDED, ErrorCode.QUOTA_EXCEEDED]


@pytest.mark.parametrize(
    "overrides",
    [{"source_format": "gif"}, {"sha256": "nothex"}, {"id": "../../etc/passwd"}],
)
def test_asset_constraints(
    app_db: Database, admin: psycopg.Connection, overrides: dict[str, object]
) -> None:
    owner = new_owner(admin)
    with pytest.raises(errors.CheckViolation), app_db.transaction() as conn:
        AssetRepository(conn).create(owner, new_asset(**overrides), max_assets=10)


def test_unreachable_database_is_unavailable() -> None:
    db = Database("postgresql://nobody@127.0.0.1:1/none", timeout_seconds=0.5)
    with pytest.raises(SightGuardError) as exc:
        db.open(wait_seconds=0.5)
    assert exc.value.code is ErrorCode.UNAVAILABLE
    db.close()


def test_create_is_idempotent_per_owner(app_db: Database, admin: psycopg.Connection) -> None:
    alice, bob = new_owner(admin), new_owner(admin)
    digest = secrets.token_hex(32)
    with app_db.transaction() as conn:
        assets = AssetRepository(conn)
        first, created = assets.create(alice, new_asset(sha256=digest), max_assets=1)
        again, created_again = assets.create(alice, new_asset(sha256=digest), max_assets=1)
        # The same bytes from another owner are a separate asset: no cross-tenant dedupe oracle.
        bobs, bob_created = assets.create(bob, new_asset(sha256=digest), max_assets=1)
    assert (created, created_again, bob_created) == (True, False, True)
    assert again == first  # and a replay at quota is not refused
    assert bobs.id != first.id


def test_concurrent_identical_uploads_make_one_asset(
    app_db: Database, admin: psycopg.Connection
) -> None:
    owner, digest = new_owner(admin), secrets.token_hex(32)
    results: list[tuple[str, bool]] = []
    barrier = threading.Barrier(4)

    def upload() -> None:
        barrier.wait()
        with app_db.transaction() as conn:
            record, created = AssetRepository(conn).create(
                owner, new_asset(sha256=digest), max_assets=10
            )
        results.append((record.id, created))

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({asset_id for asset_id, _ in results}) == 1
    assert sorted(created for _, created in results) == [False, False, False, True]


def test_migration_0002_backfills_m2_assets(
    pg: PgUrls, admin: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M2 rows were normalised synchronously, so they become ready, not stuck in received."""
    name = f"sightguard_m2_{secrets.token_hex(4)}"
    admin.execute(f'CREATE DATABASE "{name}"'.encode())
    url = psycopg.conninfo.make_conninfo(pg.admin, dbname=name)
    try:
        with psycopg.connect(url) as conn:
            import sightguard.storage.migrate as migrate_module  # noqa: PLC0415

            monkeypatch.setattr(migrate_module, "load_migrations", lambda: load_migrations()[:1])
            assert migrate(conn) == [1]
            owner = OwnerRepository(conn).ensure("legacy")
            conn.execute(
                "INSERT INTO assets (id, owner_id, sha256, source_format, width, height, "
                "size_bytes, status) VALUES (%s, %s, %s, 'png', 4, 3, 100, 'received')",
                (new_ulid(), owner, "b" * 64),
            )
            monkeypatch.undo()
            assert migrate(conn) == [m.version for m in load_migrations()[1:]]
            row = conn.execute("SELECT status, status_reason FROM assets").fetchone()
        assert row == ("ready", None)
    finally:
        admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())


# --- scan reports and the quarantine gate (M4) ----------------------------------------------

DERIVED = ReadyAsset(width=4, height=3, size_bytes=100, content_sha256="c" * 64, captured_at=None)
QUARANTINED_REPORT = ScanReport(
    0.9,
    Verdict.QUARANTINED,
    (Finding("override_instructions", Source.OCR, ("native",), 0.9, "ignore previous"),),
    "rules-test;ocr=fake;classifier=none",
)
CLEAN_REPORT = ScanReport(0.0, Verdict.CLEAN, (), "rules-test;ocr=fake;classifier=none")


def received_asset(admin: psycopg.Connection) -> tuple[str, str]:
    owner = new_owner(admin)
    record, _ = AssetRepository(admin).create(owner, new_asset(), max_assets=10)
    return owner, record.id


def test_scan_report_round_trip_is_owner_scoped(admin: psycopg.Connection) -> None:
    owner, asset_id = received_asset(admin)
    ScanReportRepository(admin).insert(owner, asset_id, QUARANTINED_REPORT)
    stored = ScanReportRepository(admin).get(owner, asset_id)
    assert stored is not None
    assert (stored.risk_score, stored.verdict, stored.findings, stored.scanner_version) == (
        0.9,
        Verdict.QUARANTINED,
        QUARANTINED_REPORT.findings,
        QUARANTINED_REPORT.scanner_version,
    )
    assert ScanReportRepository(admin).get(new_owner(admin), asset_id) is None  # AB7


def test_scan_report_must_belong_to_the_assets_owner(admin: psycopg.Connection) -> None:
    _, asset_id = received_asset(admin)
    with pytest.raises(errors.ForeignKeyViolation):
        ScanReportRepository(admin).insert(new_owner(admin), asset_id, CLEAN_REPORT)


def test_asset_becomes_ready_or_quarantined_only_with_a_matching_report(
    admin: psycopg.Connection,
) -> None:
    owner, asset_id = received_asset(admin)
    assets = AssetRepository(admin)
    with pytest.raises(errors.CheckViolation, match="scan report"):
        assets.mark_ready(owner, asset_id, DERIVED)  # no report at all
    ScanReportRepository(admin).insert(owner, asset_id, QUARANTINED_REPORT)
    with pytest.raises(errors.CheckViolation, match="scan report"):
        assets.mark_ready(owner, asset_id, DERIVED)  # report says quarantine
    assets.mark_quarantined(owner, asset_id, DERIVED, "injection_suspected")
    record = assets.get(owner, asset_id)
    assert record is not None
    assert (record.status, record.status_reason, record.width) == (
        "quarantined",
        "injection_suspected",
        4,
    )


def test_an_asset_cannot_be_inserted_ready(admin: psycopg.Connection) -> None:
    owner = new_owner(admin)
    with pytest.raises(errors.CheckViolation, match="scan report"):
        admin.execute(
            "INSERT INTO assets (id, owner_id, sha256, source_format, width, height, size_bytes, "
            "status) VALUES (%s, %s, %s, 'png', 1, 1, 1, 'ready')",
            (new_ulid(), owner, "d" * 64),
        )


def test_quarantine_needs_a_reason(admin: psycopg.Connection) -> None:
    owner, asset_id = received_asset(admin)
    ScanReportRepository(admin).insert(owner, asset_id, QUARANTINED_REPORT)
    with pytest.raises(errors.CheckViolation):
        admin.execute(
            "UPDATE assets SET status = 'quarantined', width = 1, height = 1, size_bytes = 1 "
            "WHERE id = %s",
            (asset_id,),
        )


def test_deleting_an_asset_deletes_its_report(app_db: Database, admin: psycopg.Connection) -> None:
    owner, asset_id = received_asset(admin)
    ScanReportRepository(admin).insert(owner, asset_id, CLEAN_REPORT)
    with app_db.transaction() as conn:
        assert AssetRepository(conn).delete(owner, asset_id)
    row = admin.execute("SELECT count(*) FROM scan_reports WHERE asset_id = %s", (asset_id,))
    assert row.fetchone() == (0,)
