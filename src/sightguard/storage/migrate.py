"""A small forward-only migration runner.

Migrations are SQL files named ``NNNN_description.sql`` in ``storage/migrations``. ``migrate``
takes a transaction-scoped advisory lock (so two deploys cannot race), records each applied file
with its SHA-256, refuses to run if an applied file was edited later, and applies everything
pending in one transaction: Postgres DDL is transactional, so a failure leaves no partial schema.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources

import psycopg
from psycopg import errors

_LOCK_KEY = 0x5347_4D49_4752  # "SGMIGR": one bigint key for every SightGuard migration run
_NAME_RE = re.compile(r"(\d{4})_([a-z0-9_]+)\.sql")
_CREATE_TABLE = b"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    integer PRIMARY KEY,
    name       text NOT NULL,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: bytes

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql).hexdigest()


@cache
def load_migrations() -> tuple[Migration, ...]:
    """The bundled migrations in order. Versions must run 1, 2, 3... with no gaps."""
    found = []
    for entry in resources.files("sightguard.storage").joinpath("migrations").iterdir():
        match = _NAME_RE.fullmatch(entry.name)
        if match:
            found.append(Migration(int(match[1]), match[2], entry.read_bytes()))
    found.sort(key=lambda m: m.version)
    if [m.version for m in found] != list(range(1, len(found) + 1)):
        raise MigrationError("migration versions must be contiguous from 0001")
    return tuple(found)


def migrate(conn: psycopg.Connection) -> list[int]:
    """Apply pending migrations; return the versions applied (empty when up to date)."""
    migrations = load_migrations()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
        conn.execute(_CREATE_TABLE)
        rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
        applied = {int(version): str(checksum) for version, checksum in rows}
        for m in migrations:
            if m.version in applied and applied[m.version] != m.checksum:
                raise MigrationError(f"migration {m.version:04d} changed after it was applied")
        if unknown := applied.keys() - {m.version for m in migrations}:
            raise MigrationError(f"database has unknown migrations {sorted(unknown)}; newer code?")
        pending = [m for m in migrations if m.version not in applied]
        for m in pending:
            conn.execute(m.sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (m.version, m.name, m.checksum),
            )
    return [m.version for m in pending]


def check_current(conn: psycopg.Connection) -> None:
    """Refuse to serve against a schema that is behind or ahead of this code."""
    expected = len(load_migrations())
    try:
        row = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()
    except errors.UndefinedTable:
        row = None
    current = row[0] if row and row[0] is not None else 0
    if current != expected:
        raise MigrationError(
            f"database schema is at {current}, code expects {expected}; run 'sightguard db migrate'"
        )
