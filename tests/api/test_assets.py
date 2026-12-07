"""Assets over REST in storage mode, against real Postgres.

Covers AB7 (two tenants), deny-by-default routes, scopes, metadata stripping, pagination,
quota, the audit trail, immediate revocation and database outages.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from sightguard.api.rest.app import PUBLIC_PATHS, create_app
from sightguard.auth import Scope, generate_key
from sightguard.config import Settings
from sightguard.ids import new_ulid
from sightguard.service import ImageService
from sightguard.storage.migrate import MigrationError
from sightguard.storage.repositories import KeyRepository, OwnerRepository
from tests.api.conftest import NO_RATE_LIMITS, PEPPER, TEST_LIMITS, operations
from tests.conftest import PgUrls
from tests.images import decode, disallowed_formats, encode, marker_png

MAX_ASSETS = 5


@dataclass(frozen=True)
class Tenant:
    owner_id: str
    rw: str  # assets:read + assets:write
    ro: str  # assets:read
    transform: str  # transform only
    rw_key_id: str
    ro_key_id: str


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def make_tenant(pg: PgUrls) -> Tenant:
    keys: dict[str, tuple[str, str]] = {}
    with psycopg.connect(pg.admin) as conn:
        owner = OwnerRepository(conn).ensure(f"t-{new_ulid().lower()}")
        for name, scopes in {
            "rw": {Scope.ASSETS_READ, Scope.ASSETS_WRITE},
            "ro": {Scope.ASSETS_READ},
            "transform": {Scope.TRANSFORM},
        }.items():
            key, record = generate_key(PEPPER, scopes, owner_id=owner)
            KeyRepository(conn).insert(record)
            keys[name] = (key, record.id)
    return Tenant(
        owner, keys["rw"][0], keys["ro"][0], keys["transform"][0], keys["rw"][1], keys["ro"][1]
    )


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("blobs")


@pytest.fixture(scope="module")
def storage_settings(pg: PgUrls, blob_dir: Path) -> Settings:
    return Settings(
        api_key_pepper=SecretStr(PEPPER),
        database_url=SecretStr(pg.app),
        blob_dir=blob_dir,
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
        max_assets_per_owner=MAX_ASSETS,
    )


@pytest.fixture(scope="module")
def client(storage_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(storage_settings)) as c:
        yield c


@pytest.fixture
def alice(pg: PgUrls) -> Tenant:
    return make_tenant(pg)


@pytest.fixture
def bob(pg: PgUrls) -> Tenant:
    return make_tenant(pg)


def upload(client: TestClient, key: str, data: bytes | None = None) -> dict[str, object]:
    resp = client.post(
        "/v1/assets",
        files={"image": ("x.png", data or marker_png(), "application/octet-stream")},
        headers=bearer(key),
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, object] = resp.json()
    return body


def blob_files(blob_dir: Path) -> set[str]:
    return {p.name for p in blob_dir.rglob("*") if p.is_file()}


def audit_rows(pg: PgUrls, owner_id: str) -> list[tuple[str, str, str | None]]:
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT action, outcome, key_id FROM audit_events WHERE owner_id = %s ORDER BY id",
            (owner_id,),
        ).fetchall()
    return [(a, o, k) for a, o, k in rows]


def jpeg_with_gps() -> bytes:
    img = Image.new("RGB", (30, 20), (200, 10, 10))
    exif = Image.Exif()
    exif[0x010F] = "SpyCam"  # Make
    exif[0x8825] = {2: (48.0, 51.0, 30.0)}  # GPSInfo: latitude
    return encode(img, "JPEG", exif=exif.tobytes())


# --- deny by default ------------------------------------------------------------------------


def test_every_route_requires_auth_in_storage_mode(client: TestClient) -> None:
    """AB8 in storage mode: the asset routes exist here, and none is open."""
    ops = operations(client.app)  # type: ignore[arg-type]
    assert {path for _, path in ops} >= {"/v1/assets", "/v1/assets/{asset_id}/content"}
    for method, path in ops:
        resp = client.request(method, path.replace("{asset_id}", new_ulid()))
        if path in PUBLIC_PATHS:
            assert resp.status_code != 401, path
        else:
            assert resp.status_code == 401, (method, path)


# --- happy path -----------------------------------------------------------------------------


def test_round_trip_stores_only_normalised_png(
    client: TestClient, alice: Tenant, blob_dir: Path
) -> None:
    original = jpeg_with_gps()
    created = upload(client, alice.rw, original)
    asset_id = str(created["id"])
    assert created["source_format"] == "jpeg"
    assert (created["width"], created["height"]) == (30, 20)
    assert created["status"] == "received"

    assert client.get(f"/v1/assets/{asset_id}", headers=bearer(alice.ro)).json() == created
    page = client.get("/v1/assets", headers=bearer(alice.ro)).json()
    assert [a["id"] for a in page["items"]] == [asset_id]

    resp = client.get(f"/v1/assets/{asset_id}/content", headers=bearer(alice.ro))
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-disposition"] == f'attachment; filename="{asset_id}.png"'
    stored = decode(resp.content)
    assert stored.format == "PNG"
    assert not stored.getexif()  # Make and GPS are gone (SR-07)
    assert b"SpyCam" not in resp.content
    assert resp.content != original
    assert asset_id in blob_files(blob_dir)

    assert client.delete(f"/v1/assets/{asset_id}", headers=bearer(alice.rw)).status_code == 204
    for path in (f"/v1/assets/{asset_id}", f"/v1/assets/{asset_id}/content"):
        assert client.get(path, headers=bearer(alice.ro)).status_code == 404
    assert client.delete(f"/v1/assets/{asset_id}", headers=bearer(alice.rw)).status_code == 404
    assert asset_id not in blob_files(blob_dir)  # the bytes went with the row


# --- AB7: tenant isolation ------------------------------------------------------------------


def test_other_tenant_cannot_see_or_touch_assets(
    client: TestClient, alice: Tenant, bob: Tenant
) -> None:
    asset_id = str(upload(client, alice.rw)["id"])
    for method, path in [
        ("GET", f"/v1/assets/{asset_id}"),
        ("GET", f"/v1/assets/{asset_id}/content"),
        ("DELETE", f"/v1/assets/{asset_id}"),
    ]:
        resp = client.request(method, path, headers=bearer(bob.rw))
        assert resp.status_code == 404, (method, path)
        assert resp.json()["error"] == {"code": "not_found", "message": "asset not found"}
    assert client.get("/v1/assets", headers=bearer(bob.rw)).json()["items"] == []
    # A missing ID and someone else's ID are indistinguishable (no existence oracle).
    missing = client.get(f"/v1/assets/{new_ulid()}", headers=bearer(bob.rw))
    assert missing.json() == client.get(f"/v1/assets/{asset_id}", headers=bearer(bob.rw)).json()
    # Alice's asset is untouched.
    assert client.get(f"/v1/assets/{asset_id}", headers=bearer(alice.ro)).status_code == 200


@pytest.mark.parametrize("asset_id", ["not-a-ulid", "01arz3ndektsv4rrffq69g5fav", "%2E%2E%2Fx"])
def test_malformed_ids_are_not_found(client: TestClient, alice: Tenant, asset_id: str) -> None:
    for path in (f"/v1/assets/{asset_id}", f"/v1/assets/{asset_id}/content"):
        assert client.get(path, headers=bearer(alice.ro)).status_code == 404
    assert client.delete(f"/v1/assets/{asset_id}", headers=bearer(alice.rw)).status_code == 404


# --- scopes ---------------------------------------------------------------------------------


def test_scopes_are_enforced(client: TestClient, alice: Tenant) -> None:
    asset_id = str(upload(client, alice.rw)["id"])
    files = {"image": ("x.png", marker_png(), "image/png")}
    ro = bearer(alice.ro)
    assert client.post("/v1/assets", files=files, headers=ro).status_code == 403
    assert client.delete(f"/v1/assets/{asset_id}", headers=ro).status_code == 403
    tr = bearer(alice.transform)
    assert client.get("/v1/assets", headers=tr).status_code == 403
    assert client.get(f"/v1/assets/{asset_id}", headers=tr).status_code == 403
    # The transform key still transforms in storage mode.
    resp = client.post(
        "/v1/transform", files=files, data={"spec": '{"ops": [{"op": "grayscale"}]}'}, headers=tr
    )
    assert resp.status_code == 200


# --- validation, pagination and quota -------------------------------------------------------


@pytest.mark.parametrize("fmt", ["gif", "svg", "empty"])
def test_bad_uploads_store_nothing(
    client: TestClient, alice: Tenant, blob_dir: Path, fmt: str
) -> None:
    before = blob_files(blob_dir)
    resp = client.post(
        "/v1/assets",
        files={"image": ("x.png", disallowed_formats()[fmt], "image/png")},
        headers=bearer(alice.rw),
    )
    assert resp.status_code == 415
    assert blob_files(blob_dir) == before
    assert client.get("/v1/assets", headers=bearer(alice.ro)).json()["items"] == []


def test_upload_needs_an_image_field(client: TestClient, alice: Tenant) -> None:
    resp = client.post("/v1/assets", data={"spec": "{}"}, headers=bearer(alice.rw))
    assert resp.status_code == 400


def test_pagination(client: TestClient, alice: Tenant) -> None:
    ids = [str(upload(client, alice.rw)["id"]) for _ in range(3)]
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params = {"limit": "2", **({"cursor": cursor} if cursor else {})}
        page = client.get("/v1/assets", params=params, headers=bearer(alice.ro)).json()
        seen += [a["id"] for a in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(ids, reverse=True)


@pytest.mark.parametrize(
    "params", [{"limit": "0"}, {"limit": "101"}, {"limit": "x"}, {"cursor": "../x"}]
)
def test_bad_page_params(client: TestClient, alice: Tenant, params: dict[str, str]) -> None:
    resp = client.get("/v1/assets", params=params, headers=bearer(alice.ro))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


def test_quota_leaves_no_orphaned_blobs(client: TestClient, alice: Tenant, blob_dir: Path) -> None:
    for _ in range(MAX_ASSETS):
        upload(client, alice.rw)
    before = blob_files(blob_dir)
    resp = client.post(
        "/v1/assets",
        files={"image": ("x.png", marker_png(), "image/png")},
        headers=bearer(alice.rw),
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "quota_exceeded"
    assert blob_files(blob_dir) == before


# --- audit trail and revocation -------------------------------------------------------------


def test_audit_trail(client: TestClient, pg: PgUrls, alice: Tenant, bob: Tenant) -> None:
    asset_id = str(upload(client, alice.rw)["id"])
    client.get(f"/v1/assets/{asset_id}", headers=bearer(bob.rw))  # cross-tenant probe
    client.post("/v1/assets", headers=bearer(alice.ro))  # wrong scope
    client.delete(f"/v1/assets/{asset_id}", headers=bearer(alice.rw))

    assert audit_rows(pg, alice.owner_id) == [
        ("asset.create", "ok", alice.rw_key_id),
        ("auth.denied", "permission_denied", alice.ro_key_id),
        ("asset.delete", "ok", alice.rw_key_id),
    ]
    assert ("asset.read", "not_found", bob.rw_key_id) in audit_rows(pg, bob.owner_id)


def test_unauthenticated_requests_are_audited_without_identity(
    client: TestClient, pg: PgUrls
) -> None:
    client.get("/v1/assets", headers=bearer("sg_000000000000_" + "A" * 43))
    with psycopg.connect(pg.admin) as conn:
        row = conn.execute(
            "SELECT outcome, key_id, owner_id FROM audit_events "
            "WHERE action = 'auth.denied' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row == ("unauthenticated", None, None)


def test_revocation_is_immediate(client: TestClient, pg: PgUrls, alice: Tenant) -> None:
    assert client.get("/v1/assets", headers=bearer(alice.rw)).status_code == 200
    with psycopg.connect(pg.admin) as conn:
        KeyRepository(conn).revoke(alice.rw_key_id)
    assert client.get("/v1/assets", headers=bearer(alice.rw)).status_code == 401


# --- failure modes --------------------------------------------------------------------------


def test_database_outage_is_503_without_details(storage_settings: Settings, alice: Tenant) -> None:
    service = ImageService(storage_settings)
    with TestClient(create_app(storage_settings, service)) as c:
        service.close()  # simulate losing the database
        resp = c.get("/v1/assets", headers=bearer(alice.rw))
    assert resp.status_code == 503
    assert resp.json()["error"] == {"code": "unavailable", "message": "storage unavailable"}


def test_server_refuses_an_unmigrated_database(pg: PgUrls, blob_dir: Path) -> None:
    name = f"sightguard_empty_{new_ulid().lower()}"
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        settings = Settings(
            api_key_pepper=SecretStr(PEPPER),
            database_url=SecretStr(make_conninfo(pg.admin, dbname=name)),
            blob_dir=blob_dir,
        )
        with pytest.raises(MigrationError, match="sightguard db migrate"):
            ImageService(settings)
    finally:
        with psycopg.connect(pg.admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_storage_mode_png_decodes(client: TestClient, alice: Tenant) -> None:
    """The stored image keeps the pixels: the marker pixel survives normalisation."""
    asset_id = str(upload(client, alice.rw)["id"])
    content = client.get(f"/v1/assets/{asset_id}/content", headers=bearer(alice.ro)).content
    img = Image.open(io.BytesIO(content))
    assert img.getpixel((0, 0)) == (255, 255, 255)
