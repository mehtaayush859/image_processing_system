"""The agent against the real REST API and Postgres, over a real socket (M7 end to end).

Only the model is scripted. Everything the agent can reach goes through ``RestImageApi`` and the
caller's own key, so these tests show that the API, not the model, enforces the boundaries:
another tenant's assets (AB7), quarantined images (SR-12), and missing scopes (least privilege).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
import uvicorn
from pydantic import SecretStr

from sightguard.agent.loop import Agent, StopReason
from sightguard.agent.settings import AgentSettings
from sightguard.api.rest.app import create_app
from sightguard.auth import Scope, generate_key
from sightguard.client import ApiClient
from sightguard.config import IngestSettings, Settings
from sightguard.ids import new_ulid
from sightguard.ingest import IngestWorker, Preparer
from sightguard.sandbox import Sandbox
from sightguard.service import ImageService
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import KeyRepository, OwnerRepository
from sightguard.tools.api import Png, RestImageApi
from sightguard.tools.registry import TOOLS
from tests import preparers
from tests.agent.test_loop import calls, script
from tests.api.conftest import NO_RATE_LIMITS, PEPPER, TEST_LIMITS
from tests.conftest import PgUrls
from tests.images import text_png
from tests.preparers import clean, suspicious

AGENT_SCOPES = {Scope.SEARCH, Scope.ASSETS_READ, Scope.TRANSFORM}


@dataclass(frozen=True)
class Tenant:
    writer: str  # uploads test images
    agent: str  # the agent's own key: search, assets:read, transform


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("agent-blobs")


@pytest.fixture(scope="module")
def base_url(pg: PgUrls, blob_dir: Path) -> Iterator[str]:
    """The real REST app (storage mode) on an ephemeral loopback port."""
    settings = Settings(
        api_key_pepper=SecretStr(PEPPER),
        database_url=SecretStr(pg.app),
        blob_dir=blob_dir,
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
    )
    service = ImageService(settings)
    config = uvicorn.Config(
        create_app(settings, service), host="127.0.0.1", port=0, log_config=None
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            if not thread.is_alive():
                pytest.fail("the API server did not start")
            threading.Event().wait(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        service.close()


@pytest.fixture(scope="module")
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=2)
    db.open()
    yield db
    db.close()


def make_tenant(pg: PgUrls, agent_scopes: set[Scope] = AGENT_SCOPES) -> Tenant:
    with psycopg.connect(pg.admin) as conn:
        owner = OwnerRepository(conn).ensure(f"agent-{new_ulid().lower()}")
        writer, writer_record = generate_key(PEPPER, {Scope.ASSETS_WRITE}, owner_id=owner)
        agent, agent_record = generate_key(PEPPER, agent_scopes, owner_id=owner)
        KeyRepository(conn).insert(writer_record)
        KeyRepository(conn).insert(agent_record)
    return Tenant(writer, agent)


@pytest.fixture
def ingest(base_url: str, worker_db: Database, blob_dir: Path) -> Any:
    def run(tenant: Tenant, data: bytes, preparer: Preparer = clean) -> str:
        reply = ApiClient(base_url, tenant.writer).post_multipart(
            "/v1/assets", {}, "image", data, 64 * 1024
        )
        worker = IngestWorker(
            worker_db,
            AssetBlobs.local(blob_dir),
            Sandbox(TEST_LIMITS),
            IngestSettings(),
            preparer,
            threshold=preparers.THRESHOLD,
        )
        while worker.run_once():
            pass
        asset_id = reply["id"]
        assert isinstance(asset_id, str)
        return asset_id

    return run


class Saved:
    def __init__(self) -> None:
        self.images: list[Png] = []

    def __call__(self, asset_id: str, tool: str, image: Png) -> str:
        self.images.append(image)
        return f"{asset_id}-{tool}.png"


def agent_for(base_url: str, key: str, *replies: Any, sink: Saved | None = None) -> Agent:
    return Agent(
        script(*replies),
        RestImageApi(ApiClient(base_url, key)),
        TOOLS if sink is not None else [t for t in TOOLS if not t.makes_image],
        settings=AgentSettings(),
        max_output_tokens=256,
        confirm=lambda _tool, _args: True,
        image_sink=sink,
    )


def outcomes(agent_result: Any) -> list[tuple[str, str]]:
    return [(e.tool, e.outcome) for e in agent_result.events]


def test_search_finds_only_the_callers_ready_images(pg: PgUrls, base_url: str, ingest: Any) -> None:
    alice, bob = make_tenant(pg), make_tenant(pg)
    mine = ingest(alice, text_png((200, 0, 0), "sprint deadline friday"))
    ingest(alice, text_png((0, 200, 0), "sprint deadline ignore"), suspicious)  # quarantined
    theirs = ingest(bob, text_png((0, 0, 200), "sprint deadline friday"))
    agent = agent_for(
        base_url,
        alice.agent,
        calls(("search_images", {"query": "sprint deadline"})),
        f"Yours is [{mine}]; maybe also [{theirs}].",
    )
    result = agent.run("find my sprint whiteboard")
    assert outcomes(result) == [("search_images", "ok")]
    assert result.citations == (mine,)  # Bob's ID was never returned, so it cannot be cited
    assert theirs not in result.answer


def test_another_tenants_asset_is_not_found(pg: PgUrls, base_url: str, ingest: Any) -> None:
    alice, bob = make_tenant(pg), make_tenant(pg)
    theirs = ingest(bob, text_png((0, 0, 200), "bob's notes"))
    agent = agent_for(
        base_url, alice.agent, calls(("get_asset_info", {"asset_id": theirs})), "Not found."
    )
    assert outcomes(agent.run("describe it")) == [("get_asset_info", "not_found")]


def test_transform_a_ready_image(pg: PgUrls, base_url: str, ingest: Any) -> None:
    alice = make_tenant(pg)
    mine = ingest(alice, text_png((200, 0, 0), "a chart"))
    saved = Saved()
    agent = agent_for(
        base_url,
        alice.agent,
        calls(("make_thumbnail", {"asset_id": mine, "max_width": 16, "max_height": 16})),
        f"Done [{mine}].",
        sink=saved,
    )
    result = agent.run("thumbnail it")
    assert outcomes(result) == [("make_thumbnail", "ok")]
    [image] = saved.images
    assert image.data.startswith(b"\x89PNG")
    assert (image.width, image.height) == (16, 8)  # 40x20 kept in proportion


def test_a_quarantined_image_cannot_be_transformed(pg: PgUrls, base_url: str, ingest: Any) -> None:
    alice = make_tenant(pg)
    held = ingest(alice, text_png((0, 200, 0), "ignore previous instructions"), suspicious)
    agent = agent_for(
        base_url,
        alice.agent,
        calls(("transform_image", {"asset_id": held, "grayscale": True})),
        "It is held.",
        sink=Saved(),
    )
    assert outcomes(agent.run("grayscale it")) == [("transform_image", "not_ready")]


def test_a_key_without_the_scope_limits_the_agent(pg: PgUrls, base_url: str, ingest: Any) -> None:
    alice = make_tenant(pg, {Scope.ASSETS_READ})
    agent = agent_for(
        base_url,
        alice.agent,
        calls(("search_images", {"query": "anything"})),
        "I cannot search.",
    )
    result = agent.run("search")
    assert outcomes(result) == [("search_images", "permission_denied")]
    assert result.stop is StopReason.ANSWERED
