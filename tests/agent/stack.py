"""An in-process storage-mode ``ImageService`` on the test database, plus an ingest helper, for
the web agent tests (M12): no HTTP, the same services the API uses."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from pydantic import SecretStr

from sightguard.assets import Caller
from sightguard.auth import Principal, Scope
from sightguard.config import IngestSettings, Settings
from sightguard.ids import new_ulid
from sightguard.ingest import IngestWorker, Preparer
from sightguard.sandbox import Sandbox
from sightguard.service import ImageService
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import OwnerRepository
from tests import preparers
from tests.api.conftest import NO_RATE_LIMITS, PEPPER, TEST_LIMITS
from tests.conftest import PgUrls
from tests.preparers import clean


def storage_settings(pg: PgUrls, blob_dir: Path) -> Settings:
    return Settings(
        api_key_pepper=SecretStr(PEPPER),
        database_url=SecretStr(pg.app),
        blob_dir=blob_dir,
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
    )


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("agent-web-blobs")


@pytest.fixture(scope="module")
def service(pg: PgUrls, blob_dir: Path) -> Iterator[ImageService]:
    svc = ImageService(storage_settings(pg, blob_dir))
    yield svc
    svc.close()


@pytest.fixture(scope="module")
def worker_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.worker, pool_size=2)
    db.open()
    yield db
    db.close()


def new_owner(pg: PgUrls) -> str:
    with psycopg.connect(pg.admin) as conn:
        return OwnerRepository(conn).ensure(f"web-agent-{new_ulid().lower()}")


def caller(owner: str, *scopes: Scope, key_id: str = "agent:test") -> Caller:
    return Caller(Principal(key_id, frozenset(scopes), owner), "rest")


@dataclass(frozen=True)
class Library:
    """Uploads images as an owner and runs the worker until they are processed."""

    service: ImageService
    worker_db: Database
    blob_dir: Path

    def add(self, owner: str, data: bytes, preparer: Preparer = clean) -> str:
        assets = self.service.assets
        assert assets is not None
        upload = assets.create(caller(owner, Scope.ASSETS_WRITE, key_id="writer"), data)
        worker = IngestWorker(
            self.worker_db,
            AssetBlobs.local(self.blob_dir),
            Sandbox(TEST_LIMITS),
            IngestSettings(),
            preparer,
            threshold=preparers.THRESHOLD,
        )
        while worker.run_once():
            pass
        return upload.record.id


@pytest.fixture(scope="module")
def library(service: ImageService, worker_db: Database, blob_dir: Path) -> Library:
    return Library(service, worker_db, blob_dir)
