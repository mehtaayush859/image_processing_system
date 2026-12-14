"""The scratch helpers clean up after themselves: a test run or a browser test stack must not
leave databases or login roles behind on a shared server."""

from __future__ import annotations

import os

import psycopg
import pytest

from sightguard.storage.db import APP_ROLE, WORKER_ROLE
from sightguard.storage.scratch import scratch_database
from tests.conftest import ADMIN_URL_ENV
from tests.scratch_logins import ScratchLogins, scratch_logins


@pytest.fixture
def server() -> str:
    base = os.environ.get(ADMIN_URL_ENV)
    if not base:
        if os.environ.get("CI"):
            pytest.fail(f"{ADMIN_URL_ENV} must be set in CI")
        pytest.skip(f"{ADMIN_URL_ENV} not set")
    return base


def role_exists(server: str, login: str) -> bool:
    with psycopg.connect(server) as conn:
        row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone()
    return row is not None


def login_of(url: str, group: str) -> str:
    """The role ``url`` signs in as, after checking it is a member of ``group``."""
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT current_user, pg_has_role(current_user, %s, 'MEMBER')", (group,)
        ).fetchone()
    assert row is not None
    assert row[1] is True
    return str(row[0])


def test_logins_join_their_groups_and_are_dropped_on_exit(server: str) -> None:
    with scratch_database(server, "sightguard_scratch") as admin:
        with scratch_logins(server, admin) as logins:
            created = [login_of(logins.app, APP_ROLE), login_of(logins.worker, WORKER_ROLE)]
            assert all(role_exists(server, login) for login in created)
        assert not any(role_exists(server, login) for login in created)


def test_logins_are_dropped_after_an_error(server: str) -> None:
    created: list[str] = []

    def fail_while_running(logins: ScratchLogins) -> None:
        created.append(login_of(logins.app, APP_ROLE))
        raise RuntimeError("the stack failed to start")

    with scratch_database(server, "sightguard_scratch") as admin:
        with (
            pytest.raises(RuntimeError, match="failed to start"),
            scratch_logins(server, admin) as logins,
        ):
            fail_while_running(logins)
        assert created
        assert not role_exists(server, created[0])
