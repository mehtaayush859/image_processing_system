"""SQL for owners' review requests on quarantined images (M14, migration 0012).

The app role records a request and reads its state; the worker closes it when a rescan of the
asset completes; the admin role (the operator's CLI) lists the open ones. A request holds IDs and
a time only: no free text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import psycopg


@dataclass(frozen=True, slots=True)
class OpenReview:
    """One row of the operator's review list."""

    asset_id: str
    owner_id: str
    requested_at: datetime
    risk_score: float
    scanner_version: str


class ReviewRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def request(self, owner_id: str, asset_id: str) -> datetime | None:
        """Open a request for the owner's quarantined asset, or keep the open one; returns when it
        was made. None if the owner has no such quarantined asset."""
        self._conn.execute(
            "INSERT INTO review_requests (asset_id, owner_id) "
            "SELECT id, owner_id FROM assets "
            "WHERE owner_id = %s AND id = %s AND status = 'quarantined' "
            "ON CONFLICT (asset_id) DO NOTHING",
            (owner_id, asset_id),
        )
        return self.requested_at(owner_id, asset_id)

    def requested_at(self, owner_id: str, asset_id: str) -> datetime | None:
        row = self._conn.execute(
            "SELECT requested_at FROM review_requests WHERE owner_id = %s AND asset_id = %s",
            (owner_id, asset_id),
        ).fetchone()
        return None if row is None else row[0]

    def close(self, owner_id: str, asset_id: str) -> bool:
        """Worker only: the asset was rescanned, so its request is answered."""
        cur = self._conn.execute(
            "DELETE FROM review_requests WHERE owner_id = %s AND asset_id = %s",
            (owner_id, asset_id),
        )
        return cur.rowcount == 1

    def list_open(self) -> list[OpenReview]:
        """Admin only: open requests, oldest first, with the current report's score and version."""
        rows = self._conn.execute(
            "SELECT q.asset_id, q.owner_id, q.requested_at, r.risk_score, r.scanner_version "
            "FROM review_requests AS q "
            "JOIN scan_reports AS r ON r.asset_id = q.asset_id AND r.owner_id = q.owner_id "
            "ORDER BY q.requested_at, q.asset_id"
        ).fetchall()
        return [OpenReview(*row) for row in rows]
