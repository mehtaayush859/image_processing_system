"""``AgentRuns`` on real Postgres (M12): runs in the background as the user, pause for a bound,
single-use approval, expire, keep content in memory only, and respect every limit (D66-D72)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from sightguard.agent.runs import AGENT_SCOPES, AgentRuns, RunView
from sightguard.agent.service_api import ServiceImageApi
from sightguard.agent.settings import AgentWebSettings
from sightguard.assets import Caller
from sightguard.auth import Scope
from sightguard.errors import ErrorCode, RateLimitedError, SightGuardError
from sightguard.llm.provider import ChatMessage, Completion, LlmProvider
from sightguard.service import ImageService
from sightguard.storage.agent_runs import AgentRunRepository, RunStatus
from tests.agent.stack import Library, blob_dir, caller, library, new_owner, service, worker_db
from tests.agent.test_loop import calls, script
from tests.conftest import PgUrls
from tests.images import text_png
from tests.llm.scripted import ScriptedProvider

__all__ = ["blob_dir", "library", "service", "worker_db"]  # fixtures used by name

THUMB = {"max_width": 16, "max_height": 16}


class Clock:
    """Monotonic time that moves only when a test says so."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def web(owner: str) -> Caller:
    return caller(owner, Scope.ASSETS_READ, Scope.ASSETS_WRITE, key_id="web:test-session")


def make_runs(
    service: ImageService,
    provider: LlmProvider | None,
    clock: Clock | None = None,
    **limits: Any,
) -> AgentRuns:
    assert service.db is not None
    assert service.assets is not None
    settings = AgentWebSettings.model_construct(**{**AgentWebSettings().model_dump(), **limits})
    return AgentRuns(
        service.db,
        service.assets,
        lambda c: ServiceImageApi(service, c),
        provider=provider,
        settings=settings,
        max_output_tokens=256,
        clock=clock or time.monotonic,
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


def settled(runs: AgentRuns, who: Caller, run_id: str) -> RunView:
    """The run once its background work stops (ended or waiting for a person)."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = runs.get(who, run_id)
        if view.status is not RunStatus.RUNNING:
            return view
        time.sleep(0.01)
    raise AssertionError("the run did not settle")


def row(pg: PgUrls, run_id: str) -> dict[str, Any]:
    with psycopg.connect(pg.admin) as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        found = cur.execute("SELECT * FROM agent_runs WHERE id = %s", (run_id,)).fetchone()
    assert found is not None
    return found


def audit(pg: PgUrls, owner: str) -> list[tuple[str, str, str]]:
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT action, outcome, key_id FROM audit_events WHERE owner_id = %s ORDER BY ts, id",
            (owner,),
        ).fetchall()
    return [(a, o, k) for a, o, k in rows]


def code(call: Callable[[], object]) -> ErrorCode:
    with pytest.raises(SightGuardError) as info:
        call()
    return info.value.code


def test_an_answer_stays_in_memory_and_the_table_keeps_counts(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "quarterly invoice"))
    runs = make_runs(
        service, script(calls(("search_images", {"query": "invoice"})), f"It is [{mine}].")
    )
    who = web(owner)
    started = runs.create(who, "  find my invoice  ")
    view = settled(runs, who, started.id)
    assert view.status is RunStatus.DONE
    assert view.stop_reason == "answered"
    assert view.answer == f"It is [{mine}]."
    assert view.citations == (mine,)
    assert [(s.tool, s.outcome) for s in view.steps] == [("search_images", "ok")]
    stored = row(pg, started.id)
    assert (stored["status"], stored["steps"], stored["tool_calls"]) == ("done", 2, 1)
    assert stored["finished_at"] is not None
    assert len(stored["events_sha256"]) == 64
    assert "invoice" not in str(stored)  # neither the task nor the answer (D67)
    assert [a[:2] for a in audit(pg, owner) if a[0].startswith("agent.")] == [("agent.start", "ok")]
    assert ("asset.search", "ok", f"agent:{started.id}") in audit(pg, owner)


def test_a_transform_waits_for_one_bound_single_use_approval(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service,
        script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), f"Done [{mine}]."),
    )
    who = web(owner)
    run_id = runs.create(who, "thumbnail my chart").id
    waiting = settled(runs, who, run_id)
    assert waiting.status is RunStatus.AWAITING_APPROVAL
    assert waiting.pending is not None
    assert (waiting.pending.tool, waiting.pending.asset_id) == ("make_thumbnail", mine)
    assert waiting.steps == ()  # nothing ran before the approval
    stored = row(pg, run_id)
    assert (stored["pending_tool"], stored["pending_args"]["asset_id"]) == ("make_thumbnail", mine)

    assert code(lambda: runs.decide(who, run_id, "forged", approve=True)) is ErrorCode.CONFLICT
    call_id = waiting.pending.call_id
    runs.decide(who, run_id, call_id, approve=True)
    assert code(lambda: runs.decide(who, run_id, call_id, approve=True)) is ErrorCode.CONFLICT
    done = settled(runs, who, run_id)
    assert done.status is RunStatus.DONE
    assert [(s.tool, s.outcome) for s in done.steps] == [("make_thumbnail", "ok")]
    [info] = done.outputs
    assert (info.n, info.asset_id, info.width, info.height) == (1, mine, 16, 8)
    assert runs.output(who, run_id, 1).data.startswith(b"\x89PNG")
    assert row(pg, run_id)["pending_tool"] is None
    decisions = [a[:2] for a in audit(pg, owner) if a[0] == "agent.approve"]
    assert [outcome for _, outcome in decisions] == ["conflict", "ok", "conflict"]


def test_deny_reports_a_declined_step(pg: PgUrls, service: ImageService, library: Library) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), "Understood.")
    )
    who = web(owner)
    run_id = runs.create(who, "thumbnail it").id
    pending = settled(runs, who, run_id).pending
    assert pending is not None
    runs.decide(who, run_id, pending.call_id, approve=False)
    done = settled(runs, who, run_id)
    assert [(s.tool, s.outcome) for s in done.steps] == [("make_thumbnail", "declined")]
    assert done.outputs == ()


def test_another_user_sees_nothing(pg: PgUrls, service: ImageService, library: Library) -> None:
    alice, bob = new_owner(pg), new_owner(pg)
    mine = library.add(alice, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), "Done.")
    )
    run_id = runs.create(web(alice), "thumbnail it").id
    pending = settled(runs, web(alice), run_id).pending
    assert pending is not None
    intruder = web(bob)
    assert code(lambda: runs.get(intruder, run_id)) is ErrorCode.NOT_FOUND
    assert code(lambda: runs.decide(intruder, run_id, pending.call_id, approve=True)) is (
        ErrorCode.NOT_FOUND
    )
    assert code(lambda: runs.output(intruder, run_id, 1)) is ErrorCode.NOT_FOUND
    assert runs.recent(intruder) == []
    assert [v.id for v in runs.recent(web(alice))] == [run_id]


def test_one_active_run_per_user(pg: PgUrls, service: ImageService, library: Library) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB}))))
    who = web(owner)
    settled(runs, who, runs.create(who, "first").id)
    assert code(lambda: runs.create(who, "second")) is ErrorCode.CONFLICT


def test_an_unanswered_approval_expires(
    pg: PgUrls, service: ImageService, library: Library, clock: Clock
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB}))), clock)
    who = web(owner)
    run_id = runs.create(who, "thumbnail it").id
    pending = settled(runs, who, run_id).pending
    assert pending is not None
    clock.now += 601
    expired = runs.get(who, run_id)
    assert (expired.status, expired.stop_reason, expired.pending) == (
        RunStatus.EXPIRED,
        "approval_expired",
        None,
    )
    assert code(lambda: runs.decide(who, run_id, pending.call_id, approve=True)) is (
        ErrorCode.CONFLICT
    )
    stored = row(pg, run_id)
    assert (stored["status"], stored["pending_tool"]) == ("expired", None)


def test_a_finished_run_is_forgotten_after_the_keep_time(
    pg: PgUrls, service: ImageService, clock: Clock
) -> None:
    owner = new_owner(pg)
    runs = make_runs(service, script("No images needed."), clock)
    who = web(owner)
    run_id = runs.create(who, "say hi").id
    assert settled(runs, who, run_id).answer == "No images needed."
    clock.now += 901
    gone = runs.get(who, run_id)  # from the table: status only
    assert (gone.status, gone.answer, gone.steps) == (RunStatus.DONE, None, ())
    assert runs.recent(who) == []


def test_an_erased_accounts_ended_runs_are_forgotten_at_once(
    pg: PgUrls, service: ImageService
) -> None:
    """Account deletion (R3) drops answers and images now, not after ``keep_seconds``."""
    owner, other = new_owner(pg), new_owner(pg)
    runs = make_runs(service, script("Done.", "Done."))
    ended = [runs.create(web(o), "say hi").id for o in (owner, other)]
    for o, run_id in zip((owner, other), ended, strict=True):
        assert settled(runs, web(o), run_id).answer == "Done."
    runs.forget_owner(owner)
    assert runs.recent(web(owner)) == []
    assert [v.id for v in runs.recent(web(other))] == [ended[1]]  # nobody else's


def test_no_model_means_unavailable(pg: PgUrls, service: ImageService) -> None:
    runs = make_runs(service, None)
    assert not runs.enabled
    assert code(lambda: runs.create(web(new_owner(pg)), "hi")) is ErrorCode.UNAVAILABLE


@pytest.mark.parametrize("task", ["", "   ", "x" * 2001])
def test_a_bad_task_is_refused(pg: PgUrls, service: ImageService, task: str) -> None:
    runs = make_runs(service, script())
    assert code(lambda: runs.create(web(new_owner(pg)), task)) is ErrorCode.INVALID_REQUEST


def test_starts_are_rate_limited_per_user(pg: PgUrls, service: ImageService) -> None:
    runs = make_runs(service, script("one", "two"), runs_per_hour=1)
    who = web(new_owner(pg))
    settled(runs, who, runs.create(who, "first").id)
    with pytest.raises(RateLimitedError):
        runs.create(who, "second")
    other = web(new_owner(pg))
    settled(runs, other, runs.create(other, "theirs").id)


class Gate:
    """A model that blocks until released, to hold a run in ``running``."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.model = "gate"

    def complete(self, messages: list[ChatMessage], max_tokens: int, tools: Any = ()) -> Completion:
        self.entered.set()
        assert self.release.wait(10)
        return Completion("Done.", 10, 2)


def test_the_global_cap_refuses_more_work(pg: PgUrls, service: ImageService) -> None:
    gate = Gate()
    runs = make_runs(service, gate, max_concurrent_runs=1)
    first = web(new_owner(pg))
    run_id = runs.create(first, "slow").id
    assert gate.entered.wait(10)
    assert code(lambda: runs.create(web(new_owner(pg)), "another")) is ErrorCode.BUSY
    gate.release.set()
    assert settled(runs, first, run_id).status is RunStatus.DONE


def test_a_model_outage_and_a_crash_fail_the_run(pg: PgUrls, service: ImageService) -> None:
    outage = make_runs(service, ScriptedProvider(fail=True))
    who = web(new_owner(pg))
    failed = settled(outage, who, outage.create(who, "hi").id)
    assert (failed.status, failed.stop_reason) == (RunStatus.FAILED, "unavailable")

    def boom(_: list[ChatMessage]) -> str:
        raise RuntimeError("bug")

    crash = make_runs(service, ScriptedProvider(reply=boom))
    who = web(new_owner(pg))
    crashed = settled(crash, who, crash.create(who, "hi").id)
    assert (crashed.status, crashed.stop_reason) == (RunStatus.FAILED, "internal")
    assert row(pg, crashed.id)["status"] == "failed"


def test_a_restart_fails_runs_left_open(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB}))))
    who = web(owner)
    run_id = runs.create(who, "thumbnail it").id
    settled(runs, who, run_id)
    runs.close()
    restarted = make_runs(service, script())
    view = restarted.get(who, run_id)
    assert (view.status, view.stop_reason) == (RunStatus.FAILED, "server_restarted")
    settled(restarted, who, restarted.create(who, "the user can start again").id)


def test_images_past_the_byte_cap_are_refused(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service,
        script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), "Too big."),
        max_output_bytes=10,
    )
    who = web(owner)
    run_id = runs.create(who, "thumbnail it").id
    pending = settled(runs, who, run_id).pending
    assert pending is not None
    runs.decide(who, run_id, pending.call_id, approve=True)
    done = settled(runs, who, run_id)
    assert [(s.tool, s.outcome) for s in done.steps] == [("make_thumbnail", "output_limit")]
    assert done.outputs == ()


def test_the_agent_never_gets_write_access() -> None:
    assert Scope.ASSETS_WRITE not in AGENT_SCOPES


def test_a_full_memory_forgets_the_oldest_ended_run(pg: PgUrls, service: ImageService) -> None:
    runs = make_runs(service, script("first", "second"), max_runs_in_memory=1)
    alice, bob = web(new_owner(pg)), web(new_owner(pg))
    first = settled(runs, alice, runs.create(alice, "one").id)
    settled(runs, bob, runs.create(bob, "two").id)
    assert runs.get(alice, first.id).answer is None  # dropped from memory; status from the table
    assert runs.get(alice, first.id).status is RunStatus.DONE


def test_a_full_memory_of_active_runs_is_busy(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service,
        script(calls(("make_thumbnail", {"asset_id": mine, **THUMB}))),
        max_runs_in_memory=1,
    )
    settled(runs, web(owner), runs.create(web(owner), "thumbnail it").id)  # waits for a person
    assert code(lambda: runs.create(web(new_owner(pg)), "mine")) is ErrorCode.BUSY


def test_an_unaudited_approval_puts_the_card_back(
    pg: PgUrls, service: ImageService, library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = new_owner(pg)
    mine = library.add(owner, text_png((200, 0, 0), "chart"))
    runs = make_runs(
        service, script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), "Done.")
    )
    who = web(owner)
    run_id = runs.create(who, "thumbnail it").id
    pending = settled(runs, who, run_id).pending
    assert pending is not None
    assert service.assets is not None
    real_record = service.assets.record

    def storage_down(_: object) -> None:
        raise SightGuardError(ErrorCode.UNAVAILABLE, "storage unavailable")

    monkeypatch.setattr(service.assets, "record", storage_down)
    assert code(lambda: runs.decide(who, run_id, pending.call_id, approve=True)) is (
        ErrorCode.UNAVAILABLE
    )
    still = runs.get(who, run_id)
    assert still.pending is not None
    assert still.pending.call_id == pending.call_id  # nothing ran; the same card is valid
    monkeypatch.setattr(service.assets, "record", real_record)
    runs.decide(who, run_id, pending.call_id, approve=True)
    assert settled(runs, who, run_id).status is RunStatus.DONE


def test_a_refused_row_does_not_stop_the_run(
    pg: PgUrls, service: ImageService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> bool:
        raise psycopg.errors.CheckViolation("refused")

    runs = make_runs(service, script("Fine."))
    monkeypatch.setattr(AgentRunRepository, "update", refuse)
    who = web(new_owner(pg))
    assert settled(runs, who, runs.create(who, "hi").id).answer == "Fine."
