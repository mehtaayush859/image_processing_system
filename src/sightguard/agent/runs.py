"""Web agent runs (M12): the agent loop on the server, as the signed-in user, paused for approval.

A run is one task. ``create`` checks the limits, records the run and starts it on a small thread
pool. The loop pauses before every side effect (D66); the run then waits, holding no thread, for
``decide`` with the user's Approve or Deny. Each pause gets a fresh random ``call_id`` that the
decision must quote: a stale, replayed or double-clicked decision gets 409 ``conflict`` (D69).
An unanswered card expires after ``approval_seconds``.

**What is kept where (D67).** The conversation (task, tool results), the answer and any images
the tools made stay in this process's memory only, and are dropped ``keep_seconds`` after the
run ends. The ``agent_runs`` table holds status, counters, the pending call while it waits and a
hash of the events. A restart therefore loses runs in flight: at start-up they become
``failed: server_restarted``. One process only: multi-replica state is out of scope.

**Limits (D71).** One active run per user (enforced by a unique index), a per-user start rate,
``max_concurrent_runs`` running at once across all users (more are refused as ``busy``), a cap
on runs held in memory and on image bytes per run, and the loop's own budgets. Waiting for a
person does not count against the run's wall-time budget.

**As the user (D72).** The tools act through ``ServiceImageApi`` with a principal of their own,
``agent:<run id>``, that has the user's owner but only the scopes the tools need (never
``assets:write``), so the audit log shows which reads and transforms the agent made.

Logs and audit events carry IDs, tool names, outcomes and counts, never task or answer text.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg

from sightguard.agent.loop import MAX_TASK_CHARS, Agent, AgentSession, ToolEvent
from sightguard.agent.service_api import ServiceImageApi
from sightguard.agent.settings import AgentWebSettings
from sightguard.assets import AssetService, Caller
from sightguard.auth import Principal, Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid, new_ulid
from sightguard.llm.provider import LlmProvider
from sightguard.logs import log_event
from sightguard.ratelimit import RateLimiter
from sightguard.storage.agent_runs import AgentRunRecord, AgentRunRepository, RunProgress, RunStatus
from sightguard.storage.db import Database
from sightguard.telemetry.context import current_request_id, request_scope
from sightguard.tools.api import Png
from sightguard.tools.registry import TOOLS, ToolError

# What the tools may do: read, search, ask and transform; never upload or delete.
AGENT_SCOPES: Final = frozenset({Scope.SEARCH, Scope.ASSETS_READ, Scope.TRANSFORM, Scope.ASK})
AGENT_KEY_PREFIX: Final = "agent:"
APPROVAL_EXPIRED: Final = "approval_expired"
NOT_FOUND_MESSAGE: Final = "no such agent run"
STALE_DECISION: Final = "this approval is no longer valid; reload the run"

type Clock = Callable[[], float]
type WallClock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class OutputInfo:
    n: int  # 1-based, the number in ``GET .../outputs/{n}``
    tool: str
    asset_id: str
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class PendingView:
    call_id: str
    tool: str
    arguments: dict[str, Any]  # validated: exactly what runs on approval
    asset_id: str | None
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RunView:
    """A run as its owner may see it. Content fields are empty once it left memory."""

    id: str
    status: RunStatus
    stop_reason: str | None
    created_at: datetime
    steps: tuple[ToolEvent, ...] = ()
    pending: PendingView | None = None
    answer: str | None = None
    citations: tuple[str, ...] = ()
    outputs: tuple[OutputInfo, ...] = ()


@dataclass
class _Run:
    id: str
    owner_id: str
    created_at: datetime
    agent: Agent
    session: AgentSession
    status: RunStatus = RunStatus.RUNNING
    stop_reason: str | None = None
    call_id: str | None = None
    expires: float | None = None  # monotonic deadline of the pending approval
    expires_at: datetime | None = None
    ended: float | None = None  # monotonic time the run finished
    outputs: list[tuple[OutputInfo, Png]] = field(default_factory=list)
    output_bytes: int = 0


def _events_sha256(events: list[ToolEvent]) -> str:
    """Tamper evidence for what the run did, without storing it (tool names and outcomes)."""
    canonical = json.dumps([[e.tool, e.outcome, e.asset_id] for e in events])
    return hashlib.sha256(canonical.encode()).hexdigest()


def _progress(
    session: AgentSession,
    status: RunStatus,
    stop_reason: str | None = None,
    approval_expires_at: datetime | None = None,
) -> RunProgress:
    """The row for a run in ``status``: the pending call only while it waits, the hash of what
    it did once it ended."""
    pending = session.pending if status is RunStatus.AWAITING_APPROVAL else None
    return RunProgress(
        status,
        steps=session.steps,
        tool_calls=len(session.events),
        tokens=session.tokens,
        stop_reason=stop_reason,
        pending_tool=None if pending is None else pending.tool,
        pending_args=None if pending is None else pending.arguments,
        approval_expires_at=None if pending is None else approval_expires_at,
        events_sha256=None if status.active else _events_sha256(session.events),
    )


class AgentRuns:
    def __init__(  # noqa: PLR0913  (collaborators and clocks are explicit, for testing)
        self,
        db: Database,
        assets: AssetService,
        api_for: Callable[[Caller], ServiceImageApi],
        *,
        provider: LlmProvider | None,
        settings: AgentWebSettings,
        max_output_tokens: int,
        clock: Clock = time.monotonic,
        wall_clock: WallClock = lambda: datetime.now(UTC),
    ) -> None:
        """``api_for`` builds the tools' API for a caller (``ServiceImageApi`` bound to the
        service). Marks runs left by a previous process as failed (they cannot go on)."""
        self._db = db
        self._assets = assets
        self._api_for = api_for
        self._provider = provider
        self._settings = settings
        self._max_output_tokens = max_output_tokens
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._runs: dict[str, _Run] = {}
        self._limiter = RateLimiter(
            settings.runs_per_hour / 60.0, settings.runs_per_hour, clock=clock
        )
        self._pool = ThreadPoolExecutor(
            max_workers=settings.max_concurrent_runs, thread_name_prefix="sightguard-agent"
        )
        with db.transaction() as conn:
            orphaned = AgentRunRepository(conn).fail_active()
        if orphaned:
            log_event("agent_runs_orphaned", logging.WARNING, count=orphaned)

    @property
    def enabled(self) -> bool:
        return self._provider is not None

    def close(self) -> None:
        """Stop taking work. Runs in flight end with the process (``server_restarted``)."""
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --- requests ------------------------------------------------------------------------------

    def create(self, caller: Caller, task: str) -> RunView:
        """Start ``task`` for the caller's owner. 503 ``unavailable`` without a model, 400 for a
        bad task, 429 over the start rate, 503 ``busy`` at capacity, 409 ``conflict`` while the
        user already has an active run."""
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        provider = self._provider
        if provider is None:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "the agent is not enabled on this server")
        task = task.strip()
        if not 1 <= len(task) <= MAX_TASK_CHARS:
            raise SightGuardError(
                ErrorCode.INVALID_REQUEST, f"task must be 1-{MAX_TASK_CHARS} chars"
            )
        self._limiter.acquire(owner)
        self._sweep()
        with self._lock:
            running = sum(r.status is RunStatus.RUNNING for r in self._runs.values())
            if running >= self._settings.max_concurrent_runs or not self._make_room():
                log_event("agent_busy", logging.WARNING, running=running)
                raise SightGuardError(ErrorCode.BUSY, "the agent is busy; retry shortly")
        run_id = new_ulid()
        with self._assets.audited(caller, "agent.start", owner, None) as conn:
            record = AgentRunRepository(conn).insert(owner, run_id)
        run = self._new_run(record, provider, task)
        with self._lock:
            self._runs[run.id] = run
        self._submit(run, lambda: run.agent.begin(run.session))
        log_event("agent_run_started", run=run.id, owner_id=owner)
        return self._view(run)

    def get(self, caller: Caller, run_id: str) -> RunView:
        """The caller's run; 404 for anyone else's (or an unknown ID)."""
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        self._sweep()
        run = self._owned(owner, run_id)
        if run is not None:
            return self._view(run)
        if is_ulid(run_id):
            with self._db.transaction() as conn:
                record = AgentRunRepository(conn).get(owner, run_id)
            if record is not None:
                return RunView(record.id, record.status, record.stop_reason, record.created_at)
        raise SightGuardError(ErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)

    def recent(self, caller: Caller) -> list[RunView]:
        """The caller's runs still held in memory, newest first."""
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        self._sweep()
        with self._lock:
            mine = [r for r in self._runs.values() if r.owner_id == owner]
        return [self._view(r) for r in sorted(mine, key=lambda r: r.id, reverse=True)]

    def forget_owner(self, owner_id: str) -> None:
        """Drop an erased account's ended runs (answers, images) from memory now, not after
        ``keep_seconds``. Active runs cannot exist: deletion is refused while one is."""
        with self._lock:
            for run in [r for r in self._runs.values() if r.owner_id == owner_id]:
                if run.ended is not None:
                    del self._runs[run.id]

    def decide(self, caller: Caller, run_id: str, call_id: str, *, approve: bool) -> RunView:
        """Settle the pending call quoted by ``call_id``. 404 for another user's run; 409
        ``conflict`` when nothing with that ``call_id`` is pending (stale, used or expired)."""
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        self._sweep()
        action = "agent.approve" if approve else "agent.deny"
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run.owner_id != owner:
                raise SightGuardError(ErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
            pending = run.session.pending
            card = (run.call_id, run.expires, run.expires_at)
            valid = (
                run.status is RunStatus.AWAITING_APPROVAL
                and run.call_id is not None
                and hmac.compare_digest(run.call_id.encode(), call_id.encode())
            )
            if valid:  # single use: a second click finds no call_id
                run.call_id, run.expires, run.expires_at = None, None, None
                run.status = RunStatus.RUNNING
        asset_id = pending.asset_id if pending is not None else None
        if not valid:
            self._assets.record(caller.event(action, ErrorCode.CONFLICT, owner, asset_id))
            raise SightGuardError(ErrorCode.CONFLICT, STALE_DECISION)
        try:  # no decision runs unaudited
            self._assets.record(caller.event(action, "ok", owner, asset_id))
        except SightGuardError:
            with self._lock:  # put the card back, so the person can try again
                run.call_id, run.expires, run.expires_at = card
                run.status = RunStatus.AWAITING_APPROVAL
            raise
        self._persist(run, _progress(run.session, RunStatus.RUNNING))
        self._submit(run, lambda: run.agent.resume(run.session, approved=approve))
        return self._view(run)

    def output(self, caller: Caller, run_id: str, n: int) -> Png:
        """Image ``n`` (1-based) a tool made in the caller's run, while the run is in memory."""
        owner = caller.principal.require_owner(Scope.ASSETS_READ)
        self._sweep()
        run = self._owned(owner, run_id)
        with self._lock:
            if run is None or not 1 <= n <= len(run.outputs):
                raise SightGuardError(ErrorCode.NOT_FOUND, "no such output")
            return run.outputs[n - 1][1]

    # --- internals -----------------------------------------------------------------------------

    def _owned(self, owner: str, run_id: str) -> _Run | None:
        with self._lock:
            run = self._runs.get(run_id)
        return run if run is not None and run.owner_id == owner else None

    def _new_run(self, record: AgentRunRecord, provider: LlmProvider, task: str) -> _Run:
        owner = record.owner_id
        principal = Principal(f"{AGENT_KEY_PREFIX}{record.id}", AGENT_SCOPES, owner)
        holder: list[_Run] = []

        def sink(asset_id: str, tool: str, image: Png) -> str:
            run = holder[0]
            with self._lock:
                if run.output_bytes + len(image.data) > self._settings.max_output_bytes:
                    raise ToolError("output_limit", "no room for more images in this run")
                info = OutputInfo(len(run.outputs) + 1, tool, asset_id, image.width, image.height)
                run.outputs.append((info, image))
                run.output_bytes += len(image.data)
            return f"output {info.n}"

        agent = Agent(
            provider,
            self._api_for(Caller(principal, "rest")),
            TOOLS,
            settings=self._settings,
            max_output_tokens=self._max_output_tokens,
            image_sink=sink,
            clock=self._clock,
        )
        run = _Run(record.id, owner, record.created_at, agent, agent.new_session(task))
        holder.append(run)
        return run

    def _submit(self, run: _Run, segment: Callable[[], AgentSession]) -> None:
        """Run one segment of work on the pool, under the request ID that caused it."""
        request_id = current_request_id()

        def work() -> None:
            with request_scope(request_id):
                self._work(run, segment)

        self._pool.submit(work)

    def _work(self, run: _Run, segment: Callable[[], AgentSession]) -> None:
        """One segment, then record where the run stands. Never lets an error escape: a run
        left as ``running`` would hold the user's only slot until it expired from memory."""
        try:
            session = segment()
        except SightGuardError as err:  # the model failed or is unavailable (fail closed)
            self._end(run, RunStatus.FAILED, err.code.value)
            return
        except Exception as err:  # noqa: BLE001  (thread boundary: see the docstring)
            log_event("agent_run_crashed", logging.ERROR, run=run.id, error=type(err).__name__)
            self._end(run, RunStatus.FAILED, ErrorCode.INTERNAL.value)
            return
        if session.result is not None:
            self._end(run, RunStatus.DONE, session.result.stop.value)
            return
        # Store the wait first, then show the card: a decision can only follow a stored pause.
        expires_at = self._wall_clock() + timedelta(seconds=self._settings.approval_seconds)
        waiting = RunStatus.AWAITING_APPROVAL
        self._persist(run, _progress(session, waiting, approval_expires_at=expires_at))
        with self._lock:
            run.call_id = secrets.token_urlsafe(18)
            run.expires = self._clock() + self._settings.approval_seconds
            run.expires_at = expires_at
            run.status = waiting

    def _end(self, run: _Run, status: RunStatus, reason: str) -> None:
        """Store the end, then show it: once memory says ended, the row does too, so a run
        read back from the table after it left memory is never seen as still running."""
        self._persist(run, _progress(run.session, status, reason))
        with self._lock:
            run.status, run.stop_reason, run.ended = status, reason, self._clock()
            run.call_id, run.expires, run.expires_at = None, None, None
        log_event("agent_run_ended", run=run.id, status=status.value, stop=reason)

    def _persist(self, run: _Run, progress: RunProgress) -> None:
        """Write the run's row. A storage outage is logged, not raised: memory stays the source
        of truth for a live run, and a restart fails it in the table anyway."""
        try:
            with self._db.transaction() as conn:
                AgentRunRepository(conn).update(run.owner_id, run.id, progress)
        except SightGuardError as err:  # storage down
            log_event("agent_run_unsaved", logging.WARNING, run=run.id, code=err.code.value)
        except psycopg.Error as err:  # a constraint refused the row: a bug, but keep the run going
            log_event("agent_run_unsaved", logging.ERROR, run=run.id, error=type(err).__name__)

    def _make_room(self) -> bool:
        """Under the lock: forget the oldest ended runs until one more fits. False when every run
        held is still active (then nothing is dropped)."""
        excess = len(self._runs) - self._settings.max_runs_in_memory + 1
        if excess <= 0:
            return True
        ended = sorted(
            (r for r in self._runs.values() if r.ended is not None), key=lambda r: r.ended or 0
        )
        if len(ended) < excess:
            return False
        for run in ended[:excess]:
            del self._runs[run.id]
        return True

    def _sweep(self) -> None:
        """Expire unanswered approvals and forget runs that ended ``keep_seconds`` ago."""
        now = self._clock()
        expired: list[_Run] = []
        with self._lock:
            for run in list(self._runs.values()):
                if run.status is RunStatus.AWAITING_APPROVAL and (run.expires or 0) <= now:
                    run.status, run.stop_reason, run.ended = (
                        RunStatus.EXPIRED,
                        APPROVAL_EXPIRED,
                        now,
                    )
                    run.call_id, run.expires, run.expires_at = None, None, None
                    run.outputs.clear()  # an abandoned run keeps nothing
                    run.output_bytes = 0
                    expired.append(run)
                elif run.ended is not None and now - run.ended >= self._settings.keep_seconds:
                    del self._runs[run.id]
        for run in expired:
            self._persist(run, _progress(run.session, RunStatus.EXPIRED, APPROVAL_EXPIRED))
            log_event("agent_run_ended", run=run.id, status="expired", stop=APPROVAL_EXPIRED)

    def _view(self, run: _Run) -> RunView:
        with self._lock:
            session = run.session
            result = session.result if run.status is RunStatus.DONE else None
            pending = session.pending
            shown = None
            if (
                run.status is RunStatus.AWAITING_APPROVAL
                and pending is not None
                and run.call_id is not None
                and run.expires_at is not None  # set together with call_id
            ):
                shown = PendingView(
                    run.call_id, pending.tool, pending.arguments, pending.asset_id, run.expires_at
                )
            return RunView(
                run.id,
                run.status,
                run.stop_reason,
                run.created_at,
                tuple(session.events),
                shown,
                None if result is None else result.answer,
                () if result is None else result.citations,
                tuple(info for info, _ in run.outputs),
            )
