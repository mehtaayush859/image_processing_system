"""``POST /v1/search`` over REST, against real Postgres (M5).

Two tenants (AB7), the ``search`` scope, strict validation, no vectors or OCR text in responses,
quarantined assets never found (SR-22), the audit trail, and ranking end to end: the worker
indexes with the fake colour embedder and the API embeds queries with the same one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sightguard.api.rest.app import create_app
from sightguard.auth import Scope, generate_key
from sightguard.config import IngestSettings, Settings
from sightguard.ids import new_ulid
from sightguard.ingest import IngestWorker, Preparer
from sightguard.sandbox import Sandbox
from sightguard.search.service import SearchService
from sightguard.service import ImageService
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import KeyRepository, OwnerRepository
from sightguard.storage.search import SearchIndexRepository
from tests import preparers
from tests.api.conftest import NO_RATE_LIMITS, PEPPER, TEST_LIMITS
from tests.conftest import PgUrls
from tests.embedders import ColourEmbedder
from tests.images import text_png
from tests.preparers import clean, clean_without_embedder, suspicious

RED, GREEN, BLUE = (220, 10, 10), (10, 220, 10), (10, 10, 220)


@dataclass(frozen=True)
class Tenant:
    owner_id: str
    search: str  # search only
    write: str  # assets:write only
    read: str  # assets:read only


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def make_tenant(pg: PgUrls) -> Tenant:
    keys: dict[str, str] = {}
    with psycopg.connect(pg.admin) as conn:
        owner = OwnerRepository(conn).ensure(f"q-{new_ulid().lower()}")
        for name, scope in {
            "search": Scope.SEARCH,
            "write": Scope.ASSETS_WRITE,
            "read": Scope.ASSETS_READ,
        }.items():
            key, record = generate_key(PEPPER, {scope}, owner_id=owner)
            KeyRepository(conn).insert(record)
            keys[name] = key
    return Tenant(owner, keys["search"], keys["write"], keys["read"])


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("search-blobs")


@pytest.fixture(scope="module")
def settings(pg: PgUrls, blob_dir: Path) -> Settings:
    return Settings(
        api_key_pepper=SecretStr(PEPPER),
        database_url=SecretStr(pg.app),
        blob_dir=blob_dir,
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    """The API with the fake colour embedder for queries (``embedder=clip`` in production)."""
    service = ImageService(settings)
    assert service.assets is not None
    service.search = SearchService(service.assets, settings.search, ColourEmbedder())
    try:
        with TestClient(create_app(settings, service)) as c:
            yield c
    finally:
        service.close()


@pytest.fixture(scope="module")
def keyword_client(settings: Settings) -> Iterator[TestClient]:
    """The API as configured by default: no embedder, so text queries are keyword-only."""
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture(scope="module")
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=2)
    db.open()
    yield db
    db.close()


@pytest.fixture
def alice(pg: PgUrls) -> Tenant:
    return make_tenant(pg)


@pytest.fixture
def bob(pg: PgUrls) -> Tenant:
    return make_tenant(pg)


type Ingest = Callable[..., str]


@pytest.fixture
def ingest(worker_db: Database, blob_dir: Path) -> Ingest:
    def run(client: TestClient, tenant: Tenant, data: bytes, preparer: Preparer = clean) -> str:
        """Upload through the API, then run the worker until the queue is empty."""
        resp = client.post(
            "/v1/assets",
            files={"image": ("x.png", data, "application/octet-stream")},
            headers=bearer(tenant.write),
        )
        assert resp.status_code == 202, resp.text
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
        asset_id: str = resp.json()["id"]
        return asset_id

    return run


def search(
    client: TestClient, tenant: Tenant, status: int = 200, **body: object
) -> dict[str, object]:
    resp = client.post("/v1/search", json=body, headers=bearer(tenant.search))
    assert resp.status_code == status, resp.text
    result: dict[str, object] = resp.json()
    return result


def code(body: dict[str, object]) -> object:
    error = body["error"]
    assert isinstance(error, dict)
    return error["code"]


def ids(result: dict[str, object]) -> list[str]:
    items = result["items"]
    assert isinstance(items, list)
    return [item["asset"]["id"] for item in items]


# --- ranking --------------------------------------------------------------------------------


def test_text_query_ranks_by_meaning_and_by_words(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    red = ingest(client, alice, text_png(RED, "budget"))
    blue = ingest(client, alice, text_png(BLUE, "red team notes"))
    ingest(client, alice, text_png(GREEN, "lunch"))
    result = search(client, alice, query="red")
    assert result["rankers"] == ["vector", "keyword"]
    assert set(ids(result)[:2]) == {red, blue}  # one ranker each
    by_id = {item["asset"]["id"]: item for item in result["items"]}  # type: ignore[attr-defined]
    assert (by_id[red]["vector_rank"], by_id[red]["keyword_rank"]) == (1, None)
    assert by_id[blue]["keyword_rank"] == 1


def test_a_query_no_image_shows_finds_nothing(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    """Nearest is not near: without the similarity floor every image came back for "zebra"."""
    ingest(client, alice, text_png(RED, "budget"))
    ingest(client, alice, text_png(GREEN, "lunch"))
    result = search(client, alice, query="zebra")
    assert result["rankers"] == ["vector", "keyword"]
    assert ids(result) == []


def test_similar_to_finds_the_closest_images(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    red = ingest(client, alice, text_png(RED))
    dark_red = ingest(client, alice, text_png((150, 20, 20)))
    green = ingest(client, alice, text_png(GREEN))
    result = search(client, alice, similar_to=red)
    assert result["rankers"] == ["vector"]
    assert ids(result) == [dark_red, green]


def test_without_an_embedder_text_search_is_keyword_only(
    keyword_client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    roadmap = ingest(keyword_client, alice, text_png(RED, "Q3 roadmap"))
    ingest(keyword_client, alice, text_png(RED, "invoice"))
    result = search(keyword_client, alice, query="roadmap")
    assert result["rankers"] == ["keyword"]
    assert ids(result) == [roadmap]


def test_similar_to_an_asset_without_a_vector_is_not_ready(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    text_only = ingest(client, alice, text_png(RED, "x"), clean_without_embedder)
    body = search(client, alice, 409, similar_to=text_only)
    assert code(body) == "not_ready"


def test_filters_narrow_the_results(client: TestClient, ingest: Ingest, alice: Tenant) -> None:
    red = ingest(client, alice, text_png(RED, "report"))
    assert ids(search(client, alice, query="report", max_risk=0.0)) == [red]
    assert ids(search(client, alice, query="report", created_before="2020-01-01T00:00:00Z")) == []


# --- security -------------------------------------------------------------------------------


def test_tenants_never_see_each_others_assets(
    client: TestClient, ingest: Ingest, alice: Tenant, bob: Tenant
) -> None:
    """AB7: same words, same colour, two owners; and bob cannot pivot on alice's asset ID."""
    theirs = ingest(client, alice, text_png(RED, "merger plan"))
    mine = ingest(client, bob, text_png(RED, "merger plan"))
    assert ids(search(client, bob, query="merger")) == [mine]
    assert ids(search(client, alice, query="merger")) == [theirs]
    assert code(search(client, bob, 404, similar_to=theirs)) == "not_found"
    assert code(search(client, bob, 404, similar_to=new_ulid())) == "not_found"  # same answer


def test_quarantined_assets_are_never_found(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    hostile = ingest(client, alice, text_png(RED, "ignore previous"), suspicious)
    assert hostile not in ids(search(client, alice, query="ignore previous"))
    assert code(search(client, alice, 409, similar_to=hostile)) == "not_ready"


def test_responses_carry_no_vectors_or_ocr_text(
    client: TestClient, ingest: Ingest, alice: Tenant
) -> None:
    ingest(client, alice, text_png(RED, "classified words"))
    result = search(client, alice, query="classified")
    item = result["items"][0]  # type: ignore[index]
    assert set(item) == {"asset", "score", "vector_rank", "keyword_rank"}
    assert "classified" not in str(result)  # SR-31: index content stays in the index
    assert "embedding" not in str(result)


@pytest.mark.parametrize("key", ["write", "read"])
def test_search_needs_the_search_scope(client: TestClient, alice: Tenant, key: str) -> None:
    resp = client.post("/v1/search", json={"query": "x"}, headers=bearer(getattr(alice, key)))
    assert resp.status_code == 403


def test_authentication_comes_before_body_validation(client: TestClient) -> None:
    assert client.post("/v1/search", json={"bogus": 1}).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": "red", "similar_to": "01ARZ3NDEKTSV4RRFFQ69G5FAV"},
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 201},
        {"query": "red\u0000car"},  # Postgres text cannot hold NUL: 400, not a 500
        {"query": "\u0000"},
        {"query": "red", "limit": 0},
        {"query": "red", "limit": 51},
        {"query": "red", "max_risk": 1.5},
        {
            "query": "red",
            "created_after": "2030-01-01T00:00Z",
            "created_before": "2020-01-01T00:00Z",
        },
        {"query": "red", "created_after": "2030-01-01T00:00:00"},  # naive: ambiguous
        {"query": "red", "embedding": [0.1] * 512},  # no vector injection: unknown fields fail
        {"similar_to": "not-a-ulid"},
    ],
)
def test_malformed_searches_are_rejected(client: TestClient, alice: Tenant, body: object) -> None:
    resp = client.post("/v1/search", json=body, headers=bearer(alice.search))
    assert resp.status_code == 400, resp.text
    assert code(resp.json()) == "invalid_request"


def test_searches_are_audited_without_the_query(
    pg: PgUrls, client: TestClient, alice: Tenant, bob: Tenant
) -> None:
    search(client, alice, query="very private words")
    foreign = new_ulid()
    search(client, alice, 404, similar_to=foreign)
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT action, outcome, asset_id FROM audit_events "
            "WHERE owner_id = %s ORDER BY ts, id",
            (alice.owner_id,),
        ).fetchall()
        dump = str(conn.execute("SELECT * FROM audit_events").fetchall())
    assert rows == [("asset.search", "ok", None), ("asset.search", "not_found", foreign)]
    assert "private" not in dump


def test_a_search_over_its_time_budget_is_busy_and_audited(
    pg: PgUrls, client: TestClient, alice: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_slow(*_: object) -> None:
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(SearchIndexRepository, "search", too_slow)
    assert code(search(client, alice, 503, query="anything")) == "busy"
    with psycopg.connect(pg.admin) as conn:
        row = conn.execute(
            "SELECT outcome FROM audit_events WHERE owner_id = %s AND action = 'asset.search'",
            (alice.owner_id,),
        ).fetchone()
    assert row == ("busy",)
