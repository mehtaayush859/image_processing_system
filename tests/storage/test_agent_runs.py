"""``agent_runs`` on real Postgres (M12): owner scoping, one active run per owner, state rules,
the restart sweep, and data minimisation (the table has no place for task or answer text)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import errors

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.storage.agent_runs import (
    SERVER_RESTARTED,
    AgentRunRecord,
    AgentRunRepository,
    RunProgress,
    RunStatus,
)
from sightguard.storage.db import Database
from sightguard.storage.repositories import OwnerRepository
from tests.conftest import PgUrls

ARGS = {"asset_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "max_width": 64, "max_height": 256}


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.app, pool_size=2)
    db.open()
    yield db
    db.close()


@pytest.fixture
def owner(admin: psycopg.Connection) -> str:
    return OwnerRepository(admin).ensure(f"owner-{new_ulid().lower()}")


def start(db: Database, owner: str) -> str:
    run_id = new_ulid()
    with db.transaction() as conn:
        record = AgentRunRepository(conn).insert(owner, run_id)
    assert (record.status, record.steps, record.finished_at) == (RunStatus.RUNNING, 0, None)
    return run_id


def update(db: Database, owner: str, run_id: str, progress: RunProgress) -> bool:
    with db.transaction() as conn:
        return AgentRunRepository(conn).update(owner, run_id, progress)


def find(db: Database, owner: str, run_id: str) -> AgentRunRecord | None:
    with db.transaction() as conn:
        return AgentRunRepository(conn).get(owner, run_id)


def get(db: Database, owner: str, run_id: str) -> AgentRunRecord:
    record = find(db, owner, run_id)
    assert record is not None
    return record


def awaiting() -> RunProgress:
    expires = datetime.now(UTC) + timedelta(minutes=10)
    return RunProgress(
        RunStatus.AWAITING_APPROVAL,
        steps=1,
        tool_calls=0,
        tokens=60,
        pending_tool="make_thumbnail",
        pending_args=ARGS,
        approval_expires_at=expires,
    )


def test_a_run_moves_through_its_states(app_db: Database, owner: str) -> None:
    run_id = start(app_db, owner)
    assert update(app_db, owner, run_id, awaiting())
    paused = get(app_db, owner, run_id)
    assert paused.pending_args == ARGS
    done = RunProgress(RunStatus.DONE, 2, 1, 120, "answered", events_sha256="a" * 64)
    assert update(app_db, owner, run_id, done)
    record = get(app_db, owner, run_id)
    assert record.status is RunStatus.DONE
    assert record.pending_args is None  # the arguments go once the call is settled
    assert record.finished_at is not None
    # A finished run never changes again (e.g. a late write from a stale worker thread).
    assert not update(app_db, owner, run_id, RunProgress(RunStatus.RUNNING))


def test_runs_are_owner_scoped(app_db: Database, admin: psycopg.Connection, owner: str) -> None:
    run_id = start(app_db, owner)
    stranger = OwnerRepository(admin).ensure(f"owner-{new_ulid().lower()}")
    assert find(app_db, stranger, run_id) is None
    assert not update(app_db, stranger, run_id, RunProgress(RunStatus.FAILED, stop_reason="x"))


def test_one_active_run_per_owner(app_db: Database, owner: str) -> None:
    run_id = start(app_db, owner)
    with pytest.raises(SightGuardError) as info:
        start(app_db, owner)
    assert info.value.code is ErrorCode.CONFLICT
    assert update(app_db, owner, run_id, RunProgress(RunStatus.DONE, stop_reason="answered"))
    start(app_db, owner)  # the slot is free again


def test_a_pending_call_exists_only_while_awaiting(app_db: Database, owner: str) -> None:
    run_id = start(app_db, owner)
    half = RunProgress(RunStatus.AWAITING_APPROVAL, pending_tool="make_thumbnail")
    with pytest.raises(errors.CheckViolation):
        update(app_db, owner, run_id, half)
    stray = RunProgress(
        RunStatus.RUNNING, pending_tool="x", pending_args={}, approval_expires_at=datetime.now(UTC)
    )
    with pytest.raises(errors.CheckViolation):
        update(app_db, owner, run_id, stray)


def test_restart_sweep_fails_every_active_run(
    app_db: Database, owner: str, admin: psycopg.Connection
) -> None:
    running = start(app_db, owner)
    other = OwnerRepository(admin).ensure(f"owner-{new_ulid().lower()}")
    waiting = start(app_db, other)
    assert update(app_db, other, waiting, awaiting())
    with app_db.transaction() as conn:
        assert AgentRunRepository(conn).fail_active() >= 2
    for who, run_id in ((owner, running), (other, waiting)):
        record = get(app_db, who, run_id)
        assert record.status is RunStatus.FAILED
        assert record.stop_reason == SERVER_RESTARTED
        assert record.pending_args is None


def test_the_table_has_no_place_for_content(admin: psycopg.Connection) -> None:
    """D67: task text, tool results and answers are never stored. A new column must be a
    deliberate decision, made by changing this list."""
    rows = admin.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'agent_runs'"
    ).fetchall()
    assert {r[0] for r in rows} == {
        "id", "owner_id", "status", "stop_reason", "steps", "tool_calls", "tokens",
        "pending_tool", "pending_args", "approval_expires_at", "events_sha256",
        "created_at", "updated_at", "finished_at",
    }  # fmt: skip
