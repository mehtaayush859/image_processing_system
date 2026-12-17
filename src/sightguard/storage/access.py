"""SQL for invite-only sign-up (M13b): invites, access requests and their retention.

The app role reads and consumes invites and records access requests; the admin role (the
operator's CLI) creates invites and lists requests; the worker role deletes old requests and
calls the audit purge function (migration 0011). Emails arrive already normalised.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import psycopg

MIN_AUDIT_RETENTION_DAYS = 30  # mirrors the floor enforced inside purge_audit_events


@dataclass(frozen=True, slots=True)
class AccessEntry:
    """One row of the operator's access list: an open invite or a pending request."""

    email: str
    kind: str  # "invited" or "requested"
    since: datetime  # invite created, or request last made


class InviteRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def exists(self, email: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM invites WHERE email = %s", (email,)).fetchone()
        return row is not None

    def consume(self, email: str) -> bool:
        """Delete the invite for ``email``; True if there was one. Row-locking, so two
        concurrent first sign-ins cannot both use it."""
        cur = self._conn.execute("DELETE FROM invites WHERE email = %s", (email,))
        return cur.rowcount == 1

    def add(self, email: str) -> bool:
        """Admin only. Invite ``email`` and drop its pending request; False if already invited."""
        cur = self._conn.execute(
            "INSERT INTO invites (email) VALUES (%s) ON CONFLICT (email) DO NOTHING", (email,)
        )
        self._conn.execute("DELETE FROM access_requests WHERE email = %s", (email,))
        return cur.rowcount == 1

    def remove(self, email: str) -> bool:
        """Admin only. Withdraw an unused invite and drop any request; True if either existed."""
        invites = self._conn.execute("DELETE FROM invites WHERE email = %s", (email,)).rowcount
        requests = self._conn.execute(
            "DELETE FROM access_requests WHERE email = %s", (email,)
        ).rowcount
        return bool(invites or requests)

    def list_all(self) -> list[AccessEntry]:
        """Admin only. Open invites and pending requests, newest first."""
        rows = self._conn.execute(
            "SELECT email, 'invited', created_at FROM invites "
            "UNION ALL SELECT email, 'requested', last_requested_at FROM access_requests "
            "ORDER BY 3 DESC, 1"
        ).fetchall()
        return [AccessEntry(str(email), str(kind), since) for email, kind, since in rows]


class AccessRequestRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def record(self, email: str) -> None:
        """Note that ``email`` asked to sign in without an account or invite (one row each)."""
        self._conn.execute(
            "INSERT INTO access_requests (email) VALUES (%s) "
            "ON CONFLICT (email) DO UPDATE SET last_requested_at = now()",
            (email,),
        )


def purge_access_requests(conn: psycopg.Connection, days: int) -> int:
    """Worker only. Delete requests not repeated for ``days`` days; returns how many went."""
    return conn.execute(
        "DELETE FROM access_requests WHERE last_requested_at < now() - make_interval(days => %s)",
        (days,),
    ).rowcount


def purge_audit_events(conn: psycopg.Connection, days: int) -> int:
    """Worker only. Delete audit events older than ``days`` (at least 30, enforced in SQL)."""
    row = conn.execute("SELECT purge_audit_events(%s)", (days,)).fetchone()
    return 0 if row is None else int(row[0])
