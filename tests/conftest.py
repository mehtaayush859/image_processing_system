"""Shared fixtures. ``pg`` gives each test session a fresh, migrated Postgres database.

Set ``SIGHTGUARD_TEST_ADMIN_DATABASE_URL`` to an admin connection on any Postgres 17 server
(``docker compose up -d --wait db`` locally; a service container in CI). Without it the
database tests are skipped locally and fail in CI, so they can never be skipped silently there.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import sql
from psycopg.conninfo import make_conninfo

from sightguard.logs import LOGGER
from sightguard.storage.db import APP_ROLE, WORKER_ROLE
from sightguard.storage.scratch import scratch_database
from tests import spans as span_support

span_support.install()

ADMIN_URL_ENV = "SIGHTGUARD_TEST_ADMIN_DATABASE_URL"


@dataclass(frozen=True)
class PgUrls:
    admin: str  # table owner: migrations, key admin, test setup and inspection
    app: str  # a login member of sightguard_app: what the servers use
    worker: str  # a login member of sightguard_worker: what the ingest worker uses


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    """CLI entry points call ``configure_logging``, which stops propagation to the root logger
    (where ``caplog`` listens). Undo it after each test so log assertions do not depend on order."""
    saved = (LOGGER.handlers[:], LOGGER.level, LOGGER.propagate)
    yield
    LOGGER.handlers[:], LOGGER.level, LOGGER.propagate = saved


@pytest.fixture
def spans() -> InMemorySpanExporter:
    """Finished spans of this test only (the SDK is installed once per session)."""
    span_support.EXPORTER.clear()
    return span_support.EXPORTER


@pytest.fixture(scope="session")
def pg() -> Iterator[PgUrls]:
    base = os.environ.get(ADMIN_URL_ENV)
    if not base:
        if os.environ.get("CI"):
            pytest.fail(f"{ADMIN_URL_ENV} must be set in CI")
        pytest.skip(f"{ADMIN_URL_ENV} not set (run: docker compose up -d --wait db)")
    suffix = secrets.token_hex(4)
    logins = {APP_ROLE: f"sg_test_app_{suffix}", WORKER_ROLE: f"sg_test_worker_{suffix}"}
    password = secrets.token_hex(16)
    with scratch_database(base, "sightguard_test") as admin:
        try:
            with psycopg.connect(admin) as conn:
                for role, login in logins.items():
                    conn.execute(
                        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                            sql.Identifier(login), sql.Literal(password), sql.Identifier(role)
                        )
                    )
            urls = {
                role: make_conninfo(admin, user=login, password=password)
                for role, login in logins.items()
            }
            yield PgUrls(admin, urls[APP_ROLE], urls[WORKER_ROLE])
        finally:
            with psycopg.connect(base, autocommit=True) as conn:
                for login in logins.values():
                    conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login)))
