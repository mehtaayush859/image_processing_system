"""A throwaway, migrated database: for tests, offline evaluations and the browser test stack,
never for serving. Throwaway login roles are test tooling: ``tests/scratch_logins.py``."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from sightguard.storage.migrate import migrate


@contextmanager
def scratch_database(admin_url: str, prefix: str) -> Iterator[str]:
    """Create ``<prefix>_<random>`` on the server ``admin_url`` reaches, migrate it, and yield an
    admin connection string for it. The database is dropped on exit, even after an error.

    ``admin_url`` needs CREATEDB; the yielded URL connects as that same role (the table owner).
    """
    name = f"{prefix}_{secrets.token_hex(4)}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(admin_url, dbname=name)
    try:
        with psycopg.connect(url) as conn:
            migrate(conn)
        yield url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
