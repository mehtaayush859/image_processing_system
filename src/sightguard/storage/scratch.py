"""A throwaway, migrated database and login roles: for tests, offline evaluations and the
browser test stack, never for serving."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from sightguard.storage.db import APP_ROLE, WORKER_ROLE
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


@dataclass(frozen=True)
class ScratchLogins:
    app: str  # a login member of sightguard_app: what the API servers use
    worker: str  # a login member of sightguard_worker: what the ingest worker uses


@contextmanager
def scratch_logins(server_admin_url: str, database_url: str) -> Iterator[ScratchLogins]:
    """Create throwaway login roles in the app and worker groups, and yield URLs for them that
    reach ``database_url``. The roles are dropped on exit, even after an error.

    Roles are server-wide, so ``server_admin_url`` (CREATEROLE) does the cleanup; drop the roles
    before the database (nest this inside :func:`scratch_database`).
    """
    suffix = secrets.token_hex(4)
    password = secrets.token_hex(16)
    logins = {APP_ROLE: f"sg_scratch_app_{suffix}", WORKER_ROLE: f"sg_scratch_worker_{suffix}"}
    try:
        with psycopg.connect(database_url) as conn:
            for group, login in logins.items():
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                        sql.Identifier(login), sql.Literal(password), sql.Identifier(group)
                    )
                )
        yield ScratchLogins(
            app=make_conninfo(database_url, user=logins[APP_ROLE], password=password),
            worker=make_conninfo(database_url, user=logins[WORKER_ROLE], password=password),
        )
    finally:
        with psycopg.connect(server_admin_url, autocommit=True) as conn:
            for login in logins.values():
                conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login)))
