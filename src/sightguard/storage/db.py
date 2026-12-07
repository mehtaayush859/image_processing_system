"""Postgres connection pool and error mapping.

One pool per process, shared by REST worker threads and gRPC threads. Each unit of work runs in
``Database.transaction()``: commit on success, rollback on any exception. Connection-level
failures become ``UNAVAILABLE`` with a fixed message, so driver text never reaches clients.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg_pool import ConnectionPool

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.logs import log_event

APP_ROLE = "sightguard_app"  # API servers
WORKER_ROLE = "sightguard_worker"  # ingest worker


@contextmanager
def db_errors() -> Iterator[None]:
    """Map lost connections, refused connections and pool timeouts to ``UNAVAILABLE``."""
    try:
        yield
    except psycopg.OperationalError as exc:  # PoolTimeout is a subclass
        log_event("db_unavailable", logging.WARNING, error=type(exc).__name__)
        raise SightGuardError(ErrorCode.UNAVAILABLE, "storage unavailable") from exc


class Database:
    def __init__(self, url: str, *, pool_size: int = 10, timeout_seconds: float = 5.0) -> None:
        self._pool = ConnectionPool(
            url,
            min_size=1,
            max_size=pool_size,
            timeout=timeout_seconds,
            open=False,
            name="sightguard",
        )

    def open(self, wait_seconds: float = 10.0) -> None:
        """Open the pool and wait for one connection, so a bad URL fails at start-up."""
        with db_errors():
            self._pool.open(wait=True, timeout=wait_seconds)

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def transaction(self) -> Iterator[psycopg.Connection]:
        with db_errors(), self._pool.connection() as conn:
            yield conn
