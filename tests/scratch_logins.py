"""Throwaway login roles in the app and worker groups: for the database tests and the browser
test stack (scripts/e2e_stack.py). Kept out of the shipped package: it is test tooling."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from sightguard.storage.db import APP_ROLE, WORKER_ROLE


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
