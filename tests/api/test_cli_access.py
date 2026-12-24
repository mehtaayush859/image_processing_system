"""Operator commands (M13b, M14): access list/invite/revoke, users list/disable/enable/delete,
asset takedown and rescan, and review requests, through ``sightguard.cli.main`` with the admin
role, plus their audit events."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import pytest

from sightguard import cli
from sightguard.accounts import messages
from sightguard.accounts.settings import MailSettings
from sightguard.auth import Scope, generate_key
from sightguard.cli import main
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.scan.model import ScanReport, Verdict
from sightguard.storage.accounts import UserRepository
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.repositories import (
    AssetRepository,
    JobRepository,
    KeyRepository,
    NewAsset,
    ReadyAsset,
    ScanReportRepository,
)
from sightguard.storage.reviews import ReviewRepository
from tests import preparers
from tests.api.conftest import PEPPER
from tests.conftest import PgUrls


@pytest.fixture
def admin_env(monkeypatch: pytest.MonkeyPatch, pg: PgUrls, tmp_path: Path) -> PgUrls:
    monkeypatch.setenv("SIGHTGUARD_ADMIN_DATABASE_URL", pg.admin)
    monkeypatch.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    for name in ("SIGHTGUARD_MAIL__HOST", "SIGHTGUARD_WEB__PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    return pg


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@dataclass
class FakeSmtp:
    """Stands in for ``SmtpMailer``: records what the CLI would have sent."""

    sent: list[tuple[str, str, str]] = field(default_factory=list)
    fail: bool = False

    def __call__(self, _settings: MailSettings) -> FakeSmtp:
        return self

    def send(self, to: str, subject: str, body: str) -> None:
        if self.fail:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "email delivery is unavailable")
        self.sent.append((to, subject, body))


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> FakeSmtp:
    fake = FakeSmtp()
    monkeypatch.setattr(cli, "SmtpMailer", fake)
    monkeypatch.setenv("SIGHTGUARD_MAIL__HOST", "smtp.example.com")
    monkeypatch.setenv("SIGHTGUARD_WEB__PUBLIC_URL", "https://sightguard.example.com")
    return fake


def email() -> str:
    return f"op-{new_ulid().lower()}@example.com"


def make_user(admin: psycopg.Connection, address: str) -> str:
    """An account with one live session and one active key; returns its owner ID."""
    user, _ = UserRepository(admin).get_or_create(address)
    admin.execute(
        "INSERT INTO sessions (id, user_id, secret_hash, expires_at) "
        "VALUES (%s, %s, repeat('0', 64), now() + interval '1 day')",
        (new_ulid(), user.id),
    )
    _, record = generate_key(PEPPER, [Scope.ASSETS_READ], None, user.owner_id)
    KeyRepository(admin).insert(record)
    return user.owner_id


def received(admin: psycopg.Connection, owner: str) -> str:
    record, _ = AssetRepository(admin).create(
        owner, NewAsset(new_ulid(), secrets.token_hex(32), "png"), max_assets=10_000
    )
    return record.id


def last_cli_action(admin: psycopg.Connection) -> str:
    row = admin.execute(
        "SELECT action FROM audit_events WHERE transport = 'cli' ORDER BY ts DESC, id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    return str(row[0])


def test_invite_approves_a_request_and_emails_the_invitee(
    admin_env: PgUrls,
    admin: psycopg.Connection,
    smtp: FakeSmtp,
    capsys: pytest.CaptureFixture[str],
) -> None:
    address = email()
    admin.execute("INSERT INTO access_requests (email) VALUES (%s)", (address,))
    assert main(["access", "invite", address.upper()]) == 0  # normalised
    assert f"invited {address}" in capsys.readouterr().out
    assert admin.execute("SELECT 1 FROM invites WHERE email = %s", (address,)).fetchone()
    assert not admin.execute(
        "SELECT 1 FROM access_requests WHERE email = %s", (address,)
    ).fetchone()
    to, subject, body = smtp.sent[-1]
    assert (to, subject) == (address, messages.INVITE_SUBJECT)
    assert "https://sightguard.example.com/sign-in" in body
    assert last_cli_action(admin) == "access.invite"


def test_invite_twice_says_so(admin_env: PgUrls, capsys: pytest.CaptureFixture[str]) -> None:
    address = email()
    assert main(["access", "invite", address, "--no-email"]) == 0
    assert main(["access", "invite", address, "--no-email"]) == 0
    assert "already invited" in capsys.readouterr().out


def test_an_existing_account_cannot_be_invited(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    address = email()
    make_user(admin, address)
    assert main(["access", "invite", address, "--no-email"]) == 1
    assert "already has an account" in capsys.readouterr().err


def test_a_failed_invite_email_keeps_the_invite(
    admin_env: PgUrls,
    admin: psycopg.Connection,
    smtp: FakeSmtp,
    capsys: pytest.CaptureFixture[str],
) -> None:
    smtp.fail = True
    address = email()
    assert main(["access", "invite", address]) == 0
    assert "email failed" in capsys.readouterr().err
    assert admin.execute("SELECT 1 FROM invites WHERE email = %s", (address,)).fetchone()


def test_without_mail_settings_the_invite_is_saved_with_a_note(
    admin_env: PgUrls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["access", "invite", email()]) == 0
    assert "not configured" in capsys.readouterr().err


def test_list_shows_invites_and_requests_and_revoke_removes_them(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    invited, requested = email(), email()
    admin.execute("INSERT INTO invites (email) VALUES (%s)", (invited,))
    admin.execute("INSERT INTO access_requests (email) VALUES (%s)", (requested,))
    assert main(["access", "list"]) == 0
    out = capsys.readouterr().out
    assert any(line.startswith("invited") and invited in line for line in out.splitlines())
    assert any(line.startswith("requested") and requested in line for line in out.splitlines())

    assert main(["access", "revoke", invited]) == 0
    assert main(["access", "revoke", requested]) == 0
    assert last_cli_action(admin) == "access.revoke"
    assert main(["access", "revoke", requested]) == 1
    assert "no invite or request" in capsys.readouterr().err


def test_invalid_addresses_are_refused(
    admin_env: PgUrls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["access", "invite", "not-an-email", "--no-email"]) == 1
    assert "valid email" in capsys.readouterr().err


def test_disable_ends_sessions_and_revokes_keys_and_enable_restores_sign_in(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    address = email()
    owner = make_user(admin, address)
    assert main(["users", "disable", address]) == 0
    assert last_cli_action(admin) == "user.disable"
    sessions = admin.execute(
        "SELECT count(*) FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.email = %s",
        (address,),
    ).fetchone()
    active_keys = admin.execute(
        "SELECT count(*) FROM api_keys WHERE owner_id = %s AND revoked_at IS NULL", (owner,)
    ).fetchone()
    assert sessions == active_keys == (0,)

    assert main(["users", "list"]) == 0
    line = next(row for row in capsys.readouterr().out.splitlines() if address in row)
    assert "disabled" in line

    assert main(["users", "enable", address]) == 0
    assert last_cli_action(admin) == "user.enable"
    user = UserRepository(admin).find_by_email(address)
    assert user is not None
    assert user.disabled_at is None


def test_unknown_accounts_are_reported(
    admin_env: PgUrls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["users", "disable", email()]) == 1
    assert "no account" in capsys.readouterr().err


def test_delete_needs_yes_then_erases_the_account_and_its_images(
    admin_env: PgUrls, admin: psycopg.Connection, tmp_path: Path
) -> None:
    address = email()
    owner = make_user(admin, address)
    asset_id = received(admin, owner)
    blobs = AssetBlobs.local(tmp_path)
    blobs.incoming.put(asset_id, b"raw")

    assert main(["users", "delete", address]) == 1  # no --yes
    assert main(["users", "delete", address, "--yes"]) == 0
    assert UserRepository(admin).find_by_email(address) is None
    with pytest.raises(SightGuardError):
        blobs.incoming.get(asset_id)
    assert last_cli_action(admin) == "account.delete"


def test_assets_remove_takes_any_owners_image_down(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    owner = make_user(admin, email())
    asset_id = received(admin, owner)
    assert main(["assets", "remove", asset_id]) == 0
    assert owner in capsys.readouterr().out
    assert not admin.execute("SELECT 1 FROM assets WHERE id = %s", (asset_id,)).fetchone()
    assert last_cli_action(admin) == "asset.delete"
    assert main(["assets", "remove", asset_id]) == 1
    assert main(["assets", "remove", "nope"]) == 1


def test_image_commands_need_the_blob_dir(
    admin_env: PgUrls, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SIGHTGUARD_BLOB_DIR")
    assert main(["assets", "remove", new_ulid()]) == 1
    assert "SIGHTGUARD_BLOB_DIR" in capsys.readouterr().err


QUARANTINED = ScanReport(0.9, Verdict.QUARANTINED, (preparers.SUSPICIOUS,), preparers.VERSION)


def held(admin: psycopg.Connection, owner: str) -> str:
    """A quarantined asset as the worker leaves it: report, status, finished job."""
    asset_id = received(admin, owner)
    JobRepository(admin).enqueue(asset_id)
    ScanReportRepository(admin).insert(owner, asset_id, QUARANTINED)
    ready = ReadyAsset(40, 20, 100, secrets.token_hex(32), None)
    AssetRepository(admin).mark_quarantined(owner, asset_id, ready, "injection_suspected")
    admin.execute("UPDATE ingest_jobs SET state = 'done' WHERE asset_id = %s", (asset_id,))
    return asset_id


def job_kind_and_state(admin: psycopg.Connection, asset_id: str) -> tuple[object, ...] | None:
    return admin.execute(
        "SELECT kind, state, attempts FROM ingest_jobs WHERE asset_id = %s", (asset_id,)
    ).fetchone()


def test_assets_rescan_queues_one_quarantined_image(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    owner = make_user(admin, email())
    asset_id = held(admin, owner)
    assert main(["assets", "rescan", asset_id]) == 0
    assert f"queued a rescan of {asset_id}" in capsys.readouterr().out
    assert job_kind_and_state(admin, asset_id) == ("rescan", "queued", 0)
    assert last_cli_action(admin) == "asset.rescan"

    assert main(["assets", "rescan", asset_id]) == 1  # already queued
    assert "queued or running" in capsys.readouterr().err
    assert main(["assets", "rescan", received(admin, owner)]) == 1  # not quarantined
    assert main(["assets", "rescan", new_ulid()]) == 1  # no such asset
    assert "not found" in capsys.readouterr().err
    assert main(["assets", "rescan", "nope"]) == 1


def test_assets_rescan_quarantined_queues_every_one(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    owner = make_user(admin, email())
    first, second = held(admin, owner), held(admin, owner)
    assert main(["assets", "rescan", "--quarantined"]) == 0
    out = capsys.readouterr().out
    assert f"queued a rescan of {first}" in out
    assert f"queued a rescan of {second}" in out
    assert job_kind_and_state(admin, second) == ("rescan", "queued", 0)
    audits = admin.execute(
        "SELECT owner_id, outcome FROM audit_events WHERE action = 'asset.rescan' "
        "AND asset_id = %s",
        (first,),
    ).fetchall()
    assert audits == [(owner, "queued")]

    admin.execute(
        "UPDATE ingest_jobs SET state = 'running', locked_until = now() WHERE "
        "kind = 'rescan' AND state = 'queued'"
    )  # other tests' rescans too: all taken
    assert main(["assets", "rescan", "--quarantined"]) == 0
    assert "no quarantined images to rescan" in capsys.readouterr().out


def test_assets_rescan_needs_an_id_or_quarantined() -> None:
    with pytest.raises(SystemExit):
        main(["assets", "rescan"])
    with pytest.raises(SystemExit):
        main(["assets", "rescan", new_ulid(), "--quarantined"])


def test_reviews_list_shows_open_requests(
    admin_env: PgUrls, admin: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    admin.execute("DELETE FROM review_requests")
    assert main(["reviews", "list"]) == 0
    assert "no open review requests" in capsys.readouterr().out
    owner = make_user(admin, email())
    asset_id = held(admin, owner)
    assert ReviewRepository(admin).request(owner, asset_id) is not None
    assert main(["reviews", "list"]) == 0
    line = capsys.readouterr().out.strip()
    assert asset_id in line
    assert owner in line
    assert "risk 0.90" in line
    assert preparers.VERSION in line
