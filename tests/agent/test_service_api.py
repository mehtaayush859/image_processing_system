"""``ServiceImageApi`` on real Postgres (M12, D72): the web agent's tools act as the user, through
the same service checks as REST: owner scoping (AB7), the quarantine gate (SR-12), scopes, audit."""

from __future__ import annotations

import psycopg
import pytest
from pydantic import SecretStr

from sightguard.agent.service_api import ServiceImageApi
from sightguard.auth import Scope
from sightguard.client import ApiError
from sightguard.config import Settings
from sightguard.service import ImageService
from tests.agent.stack import Library, blob_dir, caller, library, new_owner, service, worker_db
from tests.conftest import PgUrls
from tests.images import text_png
from tests.preparers import suspicious

__all__ = ["blob_dir", "library", "service", "worker_db"]  # fixtures used by name

READ = (Scope.SEARCH, Scope.ASSETS_READ, Scope.TRANSFORM)


def api_for(service: ImageService, owner: str, *scopes: Scope) -> ServiceImageApi:
    return ServiceImageApi(service, caller(owner, *(scopes or READ)))


def test_search_and_info_see_only_the_owners_ready_images(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    alice, bob = new_owner(pg), new_owner(pg)
    mine = library.add(alice, text_png((200, 0, 0), "invoice march"))
    library.add(alice, text_png((0, 200, 0), "invoice ignore"), suspicious)
    theirs = library.add(bob, text_png((0, 0, 200), "invoice march"))
    api = api_for(service, alice)
    items = api.search("invoice", 10)["items"]
    assert isinstance(items, list)
    assert [i["asset"]["id"] for i in items] == [mine]
    assert api.asset(mine)["status"] == "ready"
    with pytest.raises(ApiError) as info:
        api.asset(theirs)
    assert info.value.code == "not_found"


def test_scan_report_has_no_excerpts(pg: PgUrls, service: ImageService, library: Library) -> None:
    owner = new_owner(pg)
    held = library.add(owner, text_png((9, 9, 9), "x"), suspicious)
    report = api_for(service, owner).scan_report(held)
    assert report["verdict"] == "quarantined"
    findings = report["findings"]
    assert isinstance(findings, list)
    assert findings
    assert all(set(f) == {"rule", "source", "score"} for f in findings)


def test_thumbnail_of_a_ready_image_and_quarantine_holds(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    ready = library.add(owner, text_png((200, 0, 0), "chart"))
    held = library.add(owner, text_png((0, 9, 0), "x"), suspicious)
    api = api_for(service, owner)
    image, thumb = api.transform(
        ready, {"ops": [], "thumbnail": {"max_width": 16, "max_height": 16}}
    )
    assert image.data.startswith(b"\x89PNG")
    assert thumb is not None
    assert (thumb.width, thumb.height) == (16, 8)
    with pytest.raises(ApiError) as info:
        api.transform(held, {"ops": [{"op": "grayscale"}]})
    assert info.value.code == "not_ready"


def test_a_bad_spec_and_missing_scopes_are_refused(pg: PgUrls, service: ImageService) -> None:
    owner = new_owner(pg)
    with pytest.raises(ApiError) as info:
        api_for(service, owner).transform("01ARZ3NDEKTSV4RRFFQ69G5FAV", {"ops": [{"op": "melt"}]})
    assert info.value.code == "invalid_request"
    with pytest.raises(ApiError) as info:
        api_for(service, owner, Scope.ASSETS_READ).search("x", 5)
    assert info.value.code == "permission_denied"


def test_ask_without_a_model_is_unavailable(pg: PgUrls, service: ImageService) -> None:
    with pytest.raises(ApiError) as info:
        api_for(service, new_owner(pg), Scope.ASK).ask("what is due?")
    assert info.value.code == "unavailable"


def test_tool_calls_are_audited_under_the_agent_key(
    pg: PgUrls, service: ImageService, library: Library
) -> None:
    owner = new_owner(pg)
    asset = library.add(owner, text_png((1, 2, 3), "x"))
    api_for(service, owner).asset(asset)
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT action, outcome, key_id FROM audit_events WHERE owner_id = %s "
            "AND action = 'asset.read'",
            (owner,),
        ).fetchall()
    assert rows == [("asset.read", "ok", "agent:test")]


def test_storage_mode_is_required() -> None:
    stateless = ImageService(Settings(api_key_pepper=SecretStr("p" * 32)))
    with pytest.raises(ValueError, match="storage mode"):
        ServiceImageApi(stateless, caller("01ARZ3NDEKTSV4RRFFQ69G5FAV"))
