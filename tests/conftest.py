"""Shared fixtures. ``pg`` gives each test session a fresh, migrated Postgres database.

Set ``SIGHTGUARD_TEST_ADMIN_DATABASE_URL`` to an admin connection on any Postgres 17 server
(``docker compose up -d --wait db`` locally; a service container in CI). Without it the
database tests are skipped locally and fail in CI, so they can never be skipped silently there.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from sightguard.logs import LOGGER
from sightguard.storage.scratch import scratch_database
from tests import spans as span_support
from tests.scratch_logins import scratch_logins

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
    with scratch_database(base, "sightguard_test") as admin, scratch_logins(base, admin) as logins:
        yield PgUrls(admin, logins.app, logins.worker)
