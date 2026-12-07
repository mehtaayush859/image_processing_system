"""Integration tests on real Postgres: migrations, least-privilege role, append-only audit,
owner-scoped repositories (AB7) and the per-owner quota."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors

from sightguard.auth import Scope, generate_key
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.storage.db import Database
from sightguard.storage.migrate import MigrationError, check_current, load_migrations, migrate
from sightguard.storage.repositories import (
    AssetRepository,
    AuditEvent,
    AuditRepository,
    KeyRepository,
    NewAsset,
    OwnerRepository,
)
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
        "sha256": "a" * 64,
        "source_format": "png",
        "width": 4,
        "height": 3,
        "size_bytes": 100,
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
        "INSERT INTO owners (id, name) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', 'evil')",
        "INSERT INTO api_keys (id, owner_id, key_hash, scopes) "
        "VALUES ('aaaaaaaaaaaa', '01ARZ3NDEKTSV4RRFFQ69G5FAV', repeat('a', 64), '{}')",
        "UPDATE api_keys SET revoked_at = NULL",
        "UPDATE assets SET owner_id = owner_id",
        "SELECT * FROM audit_events",
        "UPDATE audit_events SET outcome = 'ok'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
        "DROP TABLE assets",
        "CREATE TABLE sneaky (id int)",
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
    event = AuditEvent(
        "asset.read", "not_found", "rest", "abcdefabcdef", new_ulid(), new_ulid(), "::1"
    )
    with app_db.transaction() as conn:
        event_id = AuditRepository(conn).insert(event)
    row = admin.execute(
        "SELECT action, outcome, transport, key_id, owner_id, asset_id, host(client_ip) "
        "FROM audit_events WHERE id = %s",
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
    )


# --- keys -----------------------------------------------------------------------------------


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
        created = assets.create(alice, new_asset(), max_assets=10)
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
        ids = [assets.create(owner, new_asset(), max_assets=10).id for _ in range(5)]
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
    [{"source_format": "gif"}, {"width": 0}, {"sha256": "nothex"}, {"id": "../../etc/passwd"}],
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
