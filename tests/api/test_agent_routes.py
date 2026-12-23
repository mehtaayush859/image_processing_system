"""Web agent REST routes against real Postgres (M12): browser sessions only, CSRF on every POST,
owner scoping, bound single-use approvals, downloads that are never rendered (D68-D70)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response

from sightguard.agent.runs import AgentRuns
from sightguard.agent.service_api import ServiceImageApi
from sightguard.api.rest.app import create_app
from sightguard.config import IngestSettings, Settings
from sightguard.ingest import IngestWorker
from sightguard.llm.provider import LlmProvider
from sightguard.sandbox import Sandbox
from sightguard.service import ImageService
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from tests import preparers
from tests.accounts.fakes import RecordingMailer
from tests.agent.test_loop import calls, script
from tests.api.conftest import TEST_LIMITS
from tests.api.test_web_accounts import _service, _settings, csrf, sign_in
from tests.conftest import PgUrls
from tests.images import text_png
from tests.preparers import clean

THUMB = {"max_width": 16, "max_height": 16}


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("agent-route-blobs")


@pytest.fixture(scope="module")
def mailer() -> RecordingMailer:
    return RecordingMailer()


@pytest.fixture(scope="module")
def settings(pg: PgUrls, blob_dir: Path) -> Settings:
    return _settings(pg, blob_dir)


@pytest.fixture(scope="module")
def svc(settings: Settings, mailer: RecordingMailer) -> Iterator[ImageService]:
    service = _service(settings, mailer)
    yield service
    service.close()


@pytest.fixture(scope="module")
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=2)
    db.open()
    yield db
    db.close()


class Browser:
    """One signed-in browser (its own cookie jar)."""

    def __init__(self, client: TestClient, me: dict[str, str]) -> None:
        self.client = client
        self.me = me

    def post(self, path: str, body: dict[str, Any]) -> Response:
        return self.client.post(path, json=body, headers=csrf(self.me))

    def get(self, path: str) -> Response:
        return self.client.get(path)

    def start(self, task: str) -> Response:
        return self.post("/v1/agent/runs", {"task": task})

    def settled(self, run_id: str) -> dict[str, Any]:
        """The run once its background work stops (ended or waiting for a person)."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            run: dict[str, Any] = self.get(f"/v1/agent/runs/{run_id}").json()
            if run["status"] != "running":
                return run
            time.sleep(0.01)
        raise AssertionError("the run did not settle")

    def add_image(self, worker_db: Database, blob_dir: Path, text: str = "chart") -> str:
        """Upload through the API and run the worker until the image is ready."""
        resp = self.client.post(
            "/v1/assets",
            files={"image": ("x.png", text_png((200, 0, 0), text), "application/octet-stream")},
            headers=csrf(self.me),
        )
        assert resp.status_code == 202, resp.text
        worker = IngestWorker(
            worker_db,
            AssetBlobs.local(blob_dir),
            Sandbox(TEST_LIMITS),
            IngestSettings(),
            clean,
            threshold=preparers.THRESHOLD,
        )
        while worker.run_once():
            pass
        asset_id: str = resp.json()["id"]
        return asset_id


@dataclass
class Stack:
    svc: ImageService
    settings: Settings
    mailer: RecordingMailer
    app: FastAPI
    worker_db: Database
    blob_dir: Path
    clients: list[TestClient] = field(default_factory=list)

    def model(self, provider: LlmProvider | None) -> None:
        """Give the agent this model (a fresh registry: no runs from earlier tests)."""
        svc = self.svc
        assert svc.db is not None
        assert svc.assets is not None
        if svc.agent is not None:
            svc.agent.close()
        svc.agent = AgentRuns(
            svc.db,
            svc.assets,
            lambda caller: ServiceImageApi(svc, caller),
            provider=provider,
            settings=self.settings.agent,
            max_output_tokens=256,
        )

    def browser(self) -> Browser:
        client = TestClient(self.app)
        self.clients.append(client)
        return Browser(client, sign_in(client, self.mailer))

    def image(self, browser: Browser, text: str = "chart") -> str:
        return browser.add_image(self.worker_db, self.blob_dir, text)


@pytest.fixture
def stack(
    svc: ImageService,
    settings: Settings,
    mailer: RecordingMailer,
    worker_db: Database,
    blob_dir: Path,
) -> Iterator[Stack]:
    built = Stack(svc, settings, mailer, create_app(settings, svc), worker_db, blob_dir)
    yield built
    for client in built.clients:
        client.close()


def error(resp: Response) -> tuple[int, str]:
    return resp.status_code, resp.json()["error"]["code"]


def thumbnail_run(stack: Stack, *after: str) -> tuple[Browser, str, dict[str, Any]]:
    """A signed-in user whose run is waiting to make a thumbnail of their image."""
    alice = stack.browser()
    mine = stack.image(alice)
    stack.model(script(calls(("make_thumbnail", {"asset_id": mine, **THUMB})), *after))
    started = alice.start("thumbnail my chart")
    assert started.status_code == 202, started.text
    run = alice.settled(started.json()["id"])
    assert run["status"] == "awaiting_approval"
    return alice, mine, run


def test_a_task_runs_to_an_answer(stack: Stack) -> None:
    alice = stack.browser()
    mine = stack.image(alice, "march invoice")
    stack.model(script(calls(("search_images", {"query": "invoice"})), f"See [{mine}]."))
    started = alice.start("find the invoice")
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "running"
    run = alice.settled(started.json()["id"])
    assert (run["status"], run["stop_reason"]) == ("done", "answered")
    assert run["answer"] == f"See [{mine}]."
    assert run["citations"] == [mine]
    assert run["steps"] == [{"tool": "search_images", "outcome": "ok", "asset_id": None}]
    listed = alice.get("/v1/agent/runs").json()
    assert listed["enabled"] is True
    assert [r["id"] for r in listed["items"]] == [run["id"]]


def test_approve_runs_the_shown_call_once_and_the_image_downloads(stack: Stack) -> None:
    alice, mine, run = thumbnail_run(stack, "Done.")
    pending = run["pending"]
    assert pending["tool"] == "make_thumbnail"
    assert pending["asset_id"] == mine
    assert pending["arguments"] == {"asset_id": mine, **THUMB}
    path = f"/v1/agent/runs/{run['id']}"
    assert error(alice.post(f"{path}/approve", {"call_id": "guess"})) == (409, "conflict")
    assert alice.post(f"{path}/approve", {"call_id": pending["call_id"]}).status_code == 202
    replay = alice.post(f"{path}/approve", {"call_id": pending["call_id"]})
    assert error(replay) == (409, "conflict")
    done = alice.settled(run["id"])
    assert done["status"] == "done"
    assert done["outputs"] == [
        {"n": 1, "tool": "make_thumbnail", "asset_id": mine, "width": 16, "height": 8}
    ]
    image = alice.get(f"{path}/outputs/1")
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
    assert image.headers["content-type"] == "image/png"
    assert image.headers["content-disposition"] == 'attachment; filename="agent-output-1.png"'
    assert image.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert error(alice.get(f"{path}/outputs/2")) == (404, "not_found")


def test_deny_runs_nothing(stack: Stack) -> None:
    alice, mine, run = thumbnail_run(stack, "Understood.")
    path = f"/v1/agent/runs/{run['id']}"
    assert alice.post(f"{path}/deny", {"call_id": run["pending"]["call_id"]}).status_code == 202
    done = alice.settled(run["id"])
    assert done["steps"] == [{"tool": "make_thumbnail", "outcome": "declined", "asset_id": mine}]
    assert done["outputs"] == []


def test_another_user_gets_404_everywhere(stack: Stack) -> None:
    _alice, _mine, run = thumbnail_run(stack)
    bob = stack.browser()
    path = f"/v1/agent/runs/{run['id']}"
    call = {"call_id": run["pending"]["call_id"]}
    assert error(bob.get(path)) == (404, "not_found")
    assert error(bob.post(f"{path}/approve", call)) == (404, "not_found")
    assert error(bob.post(f"{path}/deny", call)) == (404, "not_found")
    assert error(bob.get(f"{path}/outputs/1")) == (404, "not_found")
    assert bob.get("/v1/agent/runs").json()["items"] == []


def test_an_api_key_cannot_use_the_agent(stack: Stack) -> None:
    """Approvals must come from a person at the page (D68), with or without a cookie too."""
    alice, _mine, run = thumbnail_run(stack)
    created = alice.post("/v1/keys", {"name": "cli", "scopes": ["assets:read", "search"]})
    assert created.status_code == 201, created.text
    bearer = {"Authorization": f"Bearer {created.json()['key']}"}
    keyed = TestClient(stack.app)
    stack.clients.append(keyed)
    path = f"/v1/agent/runs/{run['id']}"
    call = {"call_id": run["pending"]["call_id"]}
    for resp in (
        keyed.get("/v1/agent/runs", headers=bearer),
        keyed.post("/v1/agent/runs", json={"task": "x"}, headers=bearer),
        keyed.post(f"{path}/approve", json=call, headers=bearer),
        alice.client.post(f"{path}/approve", json=call, headers={**csrf(alice.me), **bearer}),
    ):
        assert error(resp) == (403, "permission_denied")
    assert alice.settled(run["id"])["status"] == "awaiting_approval"  # nothing was approved


def test_posts_need_csrf_and_our_origin(stack: Stack) -> None:
    alice, _mine, run = thumbnail_run(stack)
    path = f"/v1/agent/runs/{run['id']}/approve"
    call = {"call_id": run["pending"]["call_id"]}
    no_token = alice.client.post(path, json=call, headers={"Origin": csrf(alice.me)["Origin"]})
    other_site = alice.client.post(
        path, json=call, headers={**csrf(alice.me), "Origin": "https://evil.example"}
    )
    for resp in (no_token, other_site, alice.client.post("/v1/agent/runs", json={"task": "x"})):
        assert error(resp) == (403, "permission_denied")
    assert alice.settled(run["id"])["status"] == "awaiting_approval"


def test_signed_out_is_401(stack: Stack) -> None:
    stack.model(script())
    anonymous = TestClient(stack.app)
    stack.clients.append(anonymous)
    assert error(anonymous.get("/v1/agent/runs")) == (401, "unauthenticated")


def test_one_run_at_a_time(stack: Stack) -> None:
    alice, _mine, _run = thumbnail_run(stack)
    assert error(alice.start("another")) == (409, "conflict")


@pytest.mark.parametrize("body", [{"task": ""}, {"task": "x" * 2001}, {"task": 3}, {}])
def test_a_bad_task_is_400(stack: Stack, body: dict[str, Any]) -> None:
    stack.model(script())
    assert error(stack.browser().post("/v1/agent/runs", body)) == (400, "invalid_request")


def test_without_a_model_the_page_learns_it_is_off(stack: Stack) -> None:
    stack.model(None)
    alice = stack.browser()
    assert alice.get("/v1/agent/runs").json() == {"enabled": False, "items": []}
    assert error(alice.start("hello")) == (503, "unavailable")


def test_the_table_holds_no_task_or_answer(stack: Stack, pg: PgUrls) -> None:
    alice = stack.browser()
    stack.model(script("The secret plan is ready."))
    run = alice.settled(alice.start("draft the secret plan").json()["id"])
    with psycopg.connect(pg.admin) as conn:
        row = conn.execute("SELECT * FROM agent_runs WHERE id = %s", (run["id"],)).fetchone()
    assert row is not None
    assert "secret" not in repr(row)
