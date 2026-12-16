"""Invite-only sign-up over REST against real Postgres (M13b).

The visitor's view: every address gets the same answer; the inbox says what happens next. The
system's view: links only for accounts and invitees, an invite is used up by the first sign-in,
and an invite withdrawn after the link went out creates nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from sightguard.accounts import messages
from sightguard.accounts.settings import SignupMode
from sightguard.api.rest.app import create_app
from sightguard.service import ImageService
from tests.accounts.fakes import RecordingMailer
from tests.api.test_web_accounts import ORIGIN, WEB, _service, _settings, new_email, request_link
from tests.conftest import PgUrls

CONTACT = "help@example.com"
INVITE_WEB = WEB.model_copy(update={"signup": SignupMode.INVITE, "contact_email": CONTACT})


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("access-blobs")


@pytest.fixture(scope="module")
def mailer() -> RecordingMailer:
    return RecordingMailer()


@pytest.fixture(scope="module")
def svc(pg: PgUrls, blob_dir: Path, mailer: RecordingMailer) -> Iterator[ImageService]:
    service = _service(_settings(pg, blob_dir, INVITE_WEB), mailer)
    yield service
    service.close()


@pytest.fixture
def client(svc: ImageService, pg: PgUrls, blob_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(_settings(pg, blob_dir, INVITE_WEB), svc)) as c:
        yield c


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


def invite(admin: psycopg.Connection, email: str) -> None:
    admin.execute("INSERT INTO invites (email) VALUES (%s)", (email,))


def verify(client: TestClient, token: str) -> int:
    resp = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    return resp.status_code


def last_mail(mailer: RecordingMailer, to: str) -> tuple[str, str]:
    subject, body = next((s, b) for t, s, b in reversed(mailer.sent) if t == to)
    return subject, body


def exists(admin: psycopg.Connection, table: str, email: str) -> bool:
    query = {
        "users": "SELECT 1 FROM users WHERE email = %s",
        "invites": "SELECT 1 FROM invites WHERE email = %s",
        "access_requests": "SELECT 1 FROM access_requests WHERE email = %s",
    }[table]
    return admin.execute(query, (email,)).fetchone() is not None


def test_config_says_invite_only_and_names_the_contact(client: TestClient) -> None:
    resp = client.get("/v1/auth/config")
    assert resp.status_code == 200
    assert resp.json() == {"signup": "invite", "contact_email": CONTACT}


def test_the_answer_is_the_same_for_invited_and_uninvited_addresses(
    client: TestClient, admin: psycopg.Connection
) -> None:
    invited, stranger = new_email(), new_email()
    invite(admin, invited)
    first, second = request_link(client, invited), request_link(client, stranger)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()


def test_an_uninvited_address_gets_a_request_note_not_a_link(
    client: TestClient, mailer: RecordingMailer, admin: psycopg.Connection
) -> None:
    email = new_email()
    assert request_link(client, email).status_code == 202
    subject, body = last_mail(mailer, email)
    assert subject == messages.REQUEST_SUBJECT
    assert "#token=" not in body
    assert CONTACT in body
    assert exists(admin, "access_requests", email)
    assert not exists(admin, "users", email)
    action = admin.execute(
        "SELECT action FROM audit_events WHERE action LIKE 'auth.%%' "
        "ORDER BY ts DESC, id DESC LIMIT 1"
    ).fetchone()
    assert action == ("auth.access_request",)


def test_asking_again_keeps_one_request(client: TestClient, admin: psycopg.Connection) -> None:
    email = new_email()
    request_link(client, email)
    request_link(client, email)
    count = admin.execute("SELECT count(*) FROM access_requests WHERE email = %s", (email,))
    assert count.fetchone() == (1,)


def test_an_invited_address_signs_up_once_and_uses_up_the_invite(
    client: TestClient, mailer: RecordingMailer, admin: psycopg.Connection
) -> None:
    email = new_email()
    invite(admin, email)
    request_link(client, email)
    assert last_mail(mailer, email)[0] == messages.LINK_SUBJECT
    assert verify(client, mailer.last_token(email)) == 200
    assert exists(admin, "users", email)
    assert not exists(admin, "invites", email)  # no lingering address

    # Later sign-ins need no invite: the account is enough.
    request_link(client, email)
    assert verify(client, mailer.last_token(email)) == 200


def test_an_invite_withdrawn_after_the_link_creates_nothing(
    client: TestClient, mailer: RecordingMailer, admin: psycopg.Connection
) -> None:
    email = new_email()
    invite(admin, email)
    request_link(client, email)
    token = mailer.last_token(email)
    admin.execute("DELETE FROM invites WHERE email = %s", (email,))
    resp = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    assert resp.status_code == 403
    assert "not invited" in resp.json()["error"]["message"]
    assert not exists(admin, "users", email)
    assert verify(client, token) == 401  # the link was used up all the same


def test_a_disabled_account_is_still_refused(
    client: TestClient, mailer: RecordingMailer, admin: psycopg.Connection
) -> None:
    email = new_email()
    invite(admin, email)
    request_link(client, email)
    assert verify(client, mailer.last_token(email)) == 200
    admin.execute("UPDATE users SET disabled_at = now() WHERE email = %s", (email,))
    request_link(client, email)
    assert verify(client, mailer.last_token(email)) == 403


@pytest.mark.parametrize(
    "statement",
    [
        # The app may read and use up invites and record requests, never create an invite
        # (that is the operator's decision) or rewrite when a request was first made.
        "INSERT INTO invites (email) VALUES ('x@example.com')",
        "UPDATE invites SET created_at = now()",
        "UPDATE access_requests SET first_requested_at = now()",
        "DELETE FROM access_requests",
    ],
)
def test_the_app_role_cannot_grant_access(pg: PgUrls, statement: str) -> None:
    with psycopg.connect(pg.app) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)
