"""SQL for ``agent_runs`` (M12): the status and counters of web agent runs, never their content.

Every per-run statement filters on ``owner_id`` (SR-13), like the asset repository. The one
active run per owner rule is enforced by a partial unique index, so it holds even if two API
requests race.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

import psycopg
from psycopg import errors, sql
from psycopg.rows import class_row
from psycopg.types.json import Jsonb

from sightguard.errors import ErrorCode, SightGuardError


class RunStatus(StrEnum):
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"
    FAILED = "failed"
    EXPIRED = "expired"

    @property
    def active(self) -> bool:
        return self in {RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL}


SERVER_RESTARTED: Final = "server_restarted"


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    id: str
    owner_id: str
    status: RunStatus
    stop_reason: str | None
    steps: int
    tool_calls: int
    tokens: int
    pending_tool: str | None
    pending_args: dict[str, Any] | None
    approval_expires_at: datetime | None
    events_sha256: str | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", RunStatus(self.status))  # the DB returns text


@dataclass(frozen=True, slots=True)
class RunProgress:
    """A run's new state. A pending call goes with ``AWAITING_APPROVAL`` only; a stop reason
    and the events hash with a finished status."""

    status: RunStatus
    steps: int = 0
    tool_calls: int = 0
    tokens: int = 0
    stop_reason: str | None = None
    pending_tool: str | None = None
    pending_args: dict[str, Any] | None = None
    approval_expires_at: datetime | None = None
    events_sha256: str | None = None


_COLUMNS: Final = sql.SQL(", ").join(sql.Identifier(f.name) for f in fields(AgentRunRecord))


class AgentRunRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, owner_id: str, run_id: str) -> AgentRunRecord:
        """A new ``running`` run. 409 ``conflict`` if the owner already has an active one."""
        cur = self._conn.cursor(row_factory=class_row(AgentRunRecord))
        try:
            row = cur.execute(
                sql.SQL(
                    "INSERT INTO agent_runs (id, owner_id, status) VALUES (%s, %s, 'running') "
                    "RETURNING {}"
                ).format(_COLUMNS),
                (run_id, owner_id),
            ).fetchone()
        except errors.UniqueViolation as err:
            raise SightGuardError(
                ErrorCode.CONFLICT, "you already have an agent run in progress"
            ) from err
        if row is None:  # pragma: no cover  (INSERT ... RETURNING always returns the row)
            raise RuntimeError("statement returned no row")
        return row

    def get(self, owner_id: str, run_id: str) -> AgentRunRecord | None:
        cur = self._conn.cursor(row_factory=class_row(AgentRunRecord))
        return cur.execute(
            sql.SQL("SELECT {} FROM agent_runs WHERE owner_id = %s AND id = %s").format(_COLUMNS),
            (owner_id, run_id),
        ).fetchone()

    def update(self, owner_id: str, run_id: str, progress: RunProgress) -> bool:
        """Record ``progress``. Only an active run changes: a finished one stays as it ended."""
        args = progress.pending_args
        cur = self._conn.execute(
            "UPDATE agent_runs SET status = %s, stop_reason = %s, steps = %s, tool_calls = %s, "
            "tokens = %s, pending_tool = %s, pending_args = %s, approval_expires_at = %s, "
            "events_sha256 = %s, updated_at = now(), "
            "finished_at = CASE WHEN %s THEN NULL ELSE now() END "
            "WHERE owner_id = %s AND id = %s AND status IN ('running', 'awaiting_approval')",
            (
                progress.status.value,
                progress.stop_reason,
                progress.steps,
                progress.tool_calls,
                progress.tokens,
                progress.pending_tool,
                None if args is None else Jsonb(args),
                progress.approval_expires_at,
                progress.events_sha256,
                progress.status.active,
                owner_id,
                run_id,
            ),
        )
        return cur.rowcount == 1

    def fail_active(self) -> int:
        """At API start-up: runs held by a previous process cannot go on (their conversation was
        in its memory), so each becomes ``failed: server_restarted``. Returns how many."""
        cur = self._conn.execute(
            "UPDATE agent_runs SET status = 'failed', stop_reason = %s, pending_tool = NULL, "
            "pending_args = NULL, approval_expires_at = NULL, updated_at = now(), "
            "finished_at = now() WHERE status IN ('running', 'awaiting_approval')",
            (SERVER_RESTARTED,),
        )
        return cur.rowcount
