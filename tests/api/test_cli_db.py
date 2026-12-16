"""Database CLI: migrations, issuing keys to owners, revocation, and their audit events."""

from __future__ import annotations

import json

import psycopg
import pytest

from sightguard.auth import ApiKeyRecord, KeyStore
from sightguard.cli import main
from sightguard.errors import SightGuardError
from sightguard.storage.repositories import KeyRepository
from tests.api.conftest import PEPPER
from tests.conftest import PgUrls


@pytest.fixture
def admin_env(monkeypatch: pytest.MonkeyPatch, pg: PgUrls) -> PgUrls:
    monkeypatch.setenv("SIGHTGUARD_ADMIN_DATABASE_URL", pg.admin)
    monkeypatch.setenv("SIGHTGUARD_API_KEY_PEPPER", PEPPER)
    return pg


def last_audit(pg: PgUrls, key_id: str) -> tuple[str, str] | None:
    with psycopg.connect(pg.admin) as conn:
        row = conn.execute(
            "SELECT action, transport FROM audit_events "
            "WHERE key_id = %s ORDER BY ts DESC, id DESC",
            (key_id,),
        ).fetchone()
    return None if row is None else (row[0], row[1])


def test_db_migrate_is_idempotent(admin_env: PgUrls, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["db", "migrate"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_issue_and_revoke_a_key(admin_env: PgUrls, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["keys", "create", "--db", "--owner", "cli-owner", "--scope", "assets:read"]
    assert main([*args, "--expires-days", "7"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["owner"] == "cli-owner"
    assert out["scopes"] == ["assets:read"]

    def lookup(key_id: str) -> ApiKeyRecord | None:
        with psycopg.connect(admin_env.app) as conn:
            return KeyRepository(conn).find(key_id)

    store = KeyStore(PEPPER, lookup)
    principal = store.authenticate(f"Bearer {out['key']}")
    assert principal.owner_id == out["owner_id"]
    assert last_audit(admin_env, out["key_id"]) == ("key.issue", "cli")

    assert main(["keys", "revoke", out["key_id"]]) == 0
    assert last_audit(admin_env, out["key_id"]) == ("key.revoke", "cli")
    with pytest.raises(SightGuardError, match="invalid API key"):
        store.authenticate(f"Bearer {out['key']}")
    assert main(["keys", "revoke", out["key_id"]]) == 1
    assert "no active key" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["keys", "create", "--db", "--scope", "transform"], "--db and --owner go together"),
        (["keys", "create", "--owner", "x", "--scope", "transform"], "--db and --owner"),
        (["keys", "create", "--db", "--owner", "Bad Name"], "owner names"),
    ],
)
def test_create_argument_errors(
    admin_env: PgUrls, capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    assert main(argv) == 1
    assert message in capsys.readouterr().err


def test_admin_url_is_required(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SIGHTGUARD_ADMIN_DATABASE_URL", raising=False)
    assert main(["db", "migrate"]) == 1
    assert "SIGHTGUARD_ADMIN_DATABASE_URL" in capsys.readouterr().err


def test_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SIGHTGUARD_ADMIN_DATABASE_URL", "postgresql://x@127.0.0.1:1/x")
    assert main(["keys", "revoke", "0123456789ab"]) == 1
    assert "cannot connect" in capsys.readouterr().err
