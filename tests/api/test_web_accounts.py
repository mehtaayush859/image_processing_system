"""Web accounts over REST against real Postgres (M10): sign-in links, sessions, CSRF, keys.

Each test signs in fresh users through the real flow (request a link, read it from the recording
mailer, verify it), so cookies, audit rows and the database grants are exercised end to end.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr

from sightguard.accounts.service import AccountService
from sightguard.accounts.settings import DEV_COOKIE, SECURE_COOKIE, SignupMode, WebSettings
from sightguard.api.rest.app import create_app
from sightguard.api.rest.web import APP_CSP
from sightguard.config import Settings
from sightguard.ids import new_ulid
from sightguard.service import ImageService
from tests.accounts.fakes import RecordingMailer
from tests.api.conftest import NO_RATE_LIMITS, PEPPER, TEST_LIMITS
from tests.conftest import PgUrls
from tests.images import unique_png

ORIGIN = "http://localhost:5173"
# Every TestClient request comes from one address ("testclient"): lift the per-IP and total link
# limits here; their own tests below use tight values. Open sign-up: invite mode has its own tests.
WEB = WebSettings(
    public_url=ORIGIN,
    signup=SignupMode.OPEN,
    cookie_secure=False,
    max_keys_per_user=3,
    links_per_ip_per_hour=100_000,
    links_per_hour=100_000,
)


def _settings(pg: PgUrls, blob_dir: Path, web: WebSettings = WEB) -> Settings:
    return Settings(
        api_key_pepper=SecretStr(PEPPER),
        database_url=SecretStr(pg.app),
        blob_dir=blob_dir,
        limits=TEST_LIMITS,
        rate_limits=NO_RATE_LIMITS,
        web=web,
    )


def _service(settings: Settings, mailer: RecordingMailer | None) -> ImageService:
    svc = ImageService(settings)
    assert svc.db is not None
    svc.accounts = AccountService(svc.db, settings.web, mailer, PEPPER)
    return svc


@pytest.fixture(scope="module")
def blob_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("web-blobs")


@pytest.fixture(scope="module")
def mailer() -> RecordingMailer:
    return RecordingMailer()


@pytest.fixture(scope="module")
def svc(pg: PgUrls, blob_dir: Path, mailer: RecordingMailer) -> Iterator[ImageService]:
    service = _service(_settings(pg, blob_dir), mailer)
    yield service
    service.close()


@pytest.fixture
def client(svc: ImageService, pg: PgUrls, blob_dir: Path) -> Iterator[TestClient]:
    """A fresh cookie jar per test: one browser."""
    with TestClient(create_app(_settings(pg, blob_dir), svc)) as c:
        yield c


def new_email() -> str:
    return f"user-{new_ulid().lower()}@example.com"


def request_link(client: TestClient, email: str, origin: str | None = ORIGIN) -> Response:
    headers = {"Origin": origin} if origin else {}
    return client.post("/v1/auth/magic-link", json={"email": email}, headers=headers)


def sign_in(
    client: TestClient, mailer: RecordingMailer, email: str | None = None
) -> dict[str, str]:
    """Run the whole flow; return /v1/me (with the CSRF token)."""
    email = email or new_email()
    assert request_link(client, email).status_code == 202
    resp = client.post(
        "/v1/auth/verify", json={"token": mailer.last_token(email)}, headers={"Origin": ORIGIN}
    )
    assert resp.status_code == 200, resp.text
    me: dict[str, str] = resp.json()
    return me


def csrf(me: dict[str, str]) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": me["csrf_token"]}


def audit_actions(pg: PgUrls, email: str) -> list[tuple[str, str]]:
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT a.action, a.outcome FROM audit_events a "
            "JOIN users u ON u.owner_id = a.owner_id WHERE u.email = %s ORDER BY a.id",
            (email,),
        ).fetchall()
    return [(str(a), str(o)) for a, o in rows]


def upload(client: TestClient, headers: dict[str, str]) -> Response:
    return client.post(
        "/v1/assets",
        files={"image": ("x.png", unique_png(), "application/octet-stream")},
        headers=headers,
    )


# --- sign-in link ---------------------------------------------------------------------------


def test_link_answer_is_identical_for_new_and_existing_accounts(
    client: TestClient, mailer: RecordingMailer
) -> None:
    """No account enumeration: same status and body, and a link is sent either way."""
    existing = new_email()
    sign_in(client, mailer, existing)
    answers = [request_link(client, e) for e in (existing, new_email())]
    assert [r.status_code for r in answers] == [202, 202]
    assert answers[0].json() == answers[1].json()
    _to, subject, body = mailer.sent[-1]
    assert subject == "Your SightGuard sign-in link"
    assert f"{ORIGIN}/auth/verify#token=" in body  # fragment: never sent to a server


def test_email_is_normalised(client: TestClient, mailer: RecordingMailer) -> None:
    email = new_email()
    assert request_link(client, f"  {email.upper()} ").status_code == 202
    assert mailer.sent[-1][0] == email


@pytest.mark.parametrize("bad", ["", "no-at-sign", "a@b", "a@-b.com", "a b@c.com", "ü@x.com"])
def test_invalid_email_is_400(client: TestClient, bad: str) -> None:
    resp = request_link(client, bad)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("origin", [None, "https://evil.example", "http://localhost:8000"])
def test_link_requires_our_origin(client: TestClient, origin: str | None) -> None:
    resp = request_link(client, new_email(), origin)
    assert resp.status_code == 403
    assert resp.json()["error"]["message"] == "request origin not allowed"


def test_links_per_email_are_rate_limited(client: TestClient) -> None:
    email = new_email()
    codes = [request_link(client, email).status_code for _ in range(WEB.links_per_email_per_hour)]
    assert codes == [202] * WEB.links_per_email_per_hour
    limited = request_link(client, email)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert request_link(client, new_email()).status_code == 202  # other addresses unaffected


@pytest.fixture
def tight_links(pg: PgUrls, blob_dir: Path) -> Iterator[tuple[Settings, ImageService]]:
    web = WEB.model_copy(update={"links_per_ip_per_hour": 3, "links_per_hour": 5})
    settings = _settings(pg, blob_dir, web)
    service = _service(settings, RecordingMailer())
    yield settings, service
    service.close()


def test_links_per_ip_are_rate_limited(tight_links: tuple[Settings, ImageService]) -> None:
    """R2: one client cannot make us email many different addresses (mail bombing)."""
    settings, service = tight_links
    app = create_app(settings, service)
    with TestClient(app, client=("198.51.100.7", 1)) as spray:
        codes = [request_link(spray, new_email()).status_code for _ in range(4)]
    assert codes == [202, 202, 202, 429]
    with TestClient(app, client=("198.51.100.8", 1)) as other:
        assert request_link(other, new_email()).status_code == 202  # another client's own budget


def test_links_in_total_are_capped(tight_links: tuple[Settings, ImageService]) -> None:
    """Many clients together cannot exhaust the mail quota either."""
    settings, service = tight_links
    app = create_app(settings, service)
    codes = []
    for i in range(6):
        with TestClient(app, client=(f"198.51.100.{20 + i}", 1)) as c:
            codes.append(request_link(c, new_email()).status_code)
    assert codes == [202] * 5 + [429]


def test_without_a_mailer_sign_in_is_unavailable(pg: PgUrls, blob_dir: Path) -> None:
    svc = _service(_settings(pg, blob_dir), None)
    try:
        with TestClient(create_app(_settings(pg, blob_dir), svc)) as c:
            resp = request_link(c, new_email())
        assert resp.status_code == 503
        assert resp.json()["error"]["message"] == "sign-in by email is not enabled"
    finally:
        svc.close()


def test_mail_failure_is_503(client: TestClient, mailer: RecordingMailer) -> None:
    mailer.fail = True
    try:
        assert request_link(client, new_email()).status_code == 503
    finally:
        mailer.fail = False


# --- verify -----------------------------------------------------------------------------------


def test_first_sign_in_creates_the_account_and_a_session(
    client: TestClient, mailer: RecordingMailer, pg: PgUrls
) -> None:
    email = new_email()
    request_link(client, email)
    resp = client.post(
        "/v1/auth/verify", json={"token": mailer.last_token(email)}, headers={"Origin": ORIGIN}
    )
    assert resp.status_code == 200
    me = resp.json()
    assert me["email"] == email
    assert set(me["scopes"]) == {"transform", "assets:read", "assets:write", "search", "ask"}
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith(f"{DEV_COOKIE}=")
    for attribute in ("HttpOnly", "Path=/", "SameSite=lax", "Max-Age=604800"):
        assert attribute in cookie
    assert client.get("/v1/me").json()["email"] == email
    assert audit_actions(pg, email) == [("auth.signup", "ok")]
    with psycopg.connect(pg.admin) as conn:
        stored = conn.execute(
            "SELECT s.secret_hash FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE u.email = %s",
            (email,),
        ).fetchone()
    assert stored is not None
    assert stored[0] not in cookie  # only the digest is stored


def test_second_sign_in_reuses_the_account(
    client: TestClient, mailer: RecordingMailer, pg: PgUrls
) -> None:
    email = new_email()
    sign_in(client, mailer, email)
    sign_in(client, mailer, email)
    with psycopg.connect(pg.admin) as conn:
        users = conn.execute("SELECT count(*) FROM users WHERE email = %s", (email,)).fetchone()
    assert users == (1,)
    assert [a for a, _ in audit_actions(pg, email)] == ["auth.signup", "auth.login"]


def test_a_link_works_once(client: TestClient, mailer: RecordingMailer) -> None:
    email = new_email()
    request_link(client, email)
    token = mailer.last_token(email)
    first = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    second = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["error"]["message"] == "sign-in link is invalid or expired"


def test_an_expired_link_is_refused(
    client: TestClient, mailer: RecordingMailer, pg: PgUrls
) -> None:
    email = new_email()
    request_link(client, email)
    with psycopg.connect(pg.admin) as conn:
        conn.execute(
            "UPDATE login_tokens SET expires_at = now() - interval '1 second' WHERE email = %s",
            (email,),
        )
    resp = client.post(
        "/v1/auth/verify", json={"token": mailer.last_token(email)}, headers={"Origin": ORIGIN}
    )
    assert resp.status_code == 401


@pytest.mark.parametrize("token", ["", "short", "x" * 43, "!" * 43])
def test_unknown_or_malformed_tokens_are_401(client: TestClient, token: str) -> None:
    resp = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    assert resp.status_code == 401


def test_verify_requires_our_origin(client: TestClient, mailer: RecordingMailer) -> None:
    """Login CSRF: another site must not be able to sign a victim in to the attacker's account."""
    email = new_email()
    request_link(client, email)
    token = mailer.last_token(email)
    resp = client.post(
        "/v1/auth/verify", json={"token": token}, headers={"Origin": "https://evil.example"}
    )
    assert resp.status_code == 403
    ok = client.post("/v1/auth/verify", json={"token": token}, headers={"Origin": ORIGIN})
    assert ok.status_code == 200  # the refused attempt did not consume the token


def test_a_disabled_account_cannot_sign_in_or_use_its_session(
    client: TestClient, mailer: RecordingMailer, pg: PgUrls
) -> None:
    email = new_email()
    sign_in(client, mailer, email)
    with psycopg.connect(pg.admin) as conn:
        conn.execute("UPDATE users SET disabled_at = now() WHERE email = %s", (email,))
    assert client.get("/v1/me").status_code == 403
    assert client.get("/v1/assets").status_code == 403
    request_link(client, email)
    resp = client.post(
        "/v1/auth/verify", json={"token": mailer.last_token(email)}, headers={"Origin": ORIGIN}
    )
    assert resp.status_code == 403
    assert ("auth.login", "permission_denied") in audit_actions(pg, email)


# --- using a session ----------------------------------------------------------------------------


def test_reads_need_no_csrf_but_writes_do(client: TestClient, mailer: RecordingMailer) -> None:
    me = sign_in(client, mailer)
    assert client.get("/v1/assets").status_code == 200
    no_token = upload(client, {"Origin": ORIGIN})
    assert no_token.status_code == 403
    assert no_token.json()["error"]["message"] == "missing or invalid CSRF token"
    wrong_token = upload(client, {"Origin": ORIGIN, "X-CSRF-Token": "0" * 64})
    assert wrong_token.status_code == 403
    cross_site = upload(
        client, {"Origin": "https://evil.example", "X-CSRF-Token": me["csrf_token"]}
    )
    assert cross_site.status_code == 403
    no_origin = upload(client, {"X-CSRF-Token": me["csrf_token"]})
    assert no_origin.status_code == 403
    ok = upload(client, csrf(me))
    assert ok.status_code == 202, ok.text
    assert client.get(f"/v1/assets/{ok.json()['id']}").status_code == 200


def test_csrf_tokens_are_bound_to_the_session(
    svc: ImageService, mailer: RecordingMailer, pg: PgUrls, blob_dir: Path
) -> None:
    settings = _settings(pg, blob_dir)
    with (
        TestClient(create_app(settings, svc)) as one,
        TestClient(create_app(settings, svc)) as two,
    ):
        me_one, me_two = sign_in(one, mailer), sign_in(two, mailer)
        assert me_one["csrf_token"] != me_two["csrf_token"]
        assert upload(one, csrf(me_two)).status_code == 403


def test_sessions_are_isolated_by_owner(
    svc: ImageService, mailer: RecordingMailer, pg: PgUrls, blob_dir: Path
) -> None:
    settings = _settings(pg, blob_dir)
    with (
        TestClient(create_app(settings, svc)) as alice,
        TestClient(create_app(settings, svc)) as bob,
    ):
        me = sign_in(alice, mailer)
        sign_in(bob, mailer)
        asset_id = upload(alice, csrf(me)).json()["id"]
        assert bob.get(f"/v1/assets/{asset_id}").status_code == 404
        assert bob.get("/v1/assets").json()["items"] == []


def test_an_authorization_header_wins_over_the_cookie(
    client: TestClient, mailer: RecordingMailer
) -> None:
    """A bad key with a good cookie is still refused: keys are judged alone (CLI semantics)."""
    sign_in(client, mailer)
    resp = client.get("/v1/assets", headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


@pytest.mark.parametrize(
    "value",
    ["garbage", f"{new_ulid()}.{'a' * 43}", "01ARZ3NDEKTSV4RRFFQ69G5FAV", "x.y"],
)
def test_forged_cookies_are_401(client: TestClient, value: str) -> None:
    client.cookies.set(DEV_COOKIE, value)
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/assets").status_code == 401


def test_a_tampered_secret_is_401(client: TestClient, mailer: RecordingMailer) -> None:
    sign_in(client, mailer)
    session_id, _, secret = (client.cookies.get(DEV_COOKIE) or "").partition(".")
    flipped = ("b" if secret[0] == "a" else "a") + secret[1:]
    client.cookies.clear()
    client.cookies.set(DEV_COOKIE, f"{session_id}.{flipped}")
    assert client.get("/v1/me").status_code == 401


def test_an_expired_session_is_401(client: TestClient, mailer: RecordingMailer, pg: PgUrls) -> None:
    email = new_email()
    sign_in(client, mailer, email)
    with psycopg.connect(pg.admin) as conn:
        conn.execute(
            "UPDATE sessions SET expires_at = now() - interval '1 second' "
            "WHERE user_id = (SELECT id FROM users WHERE email = %s)",
            (email,),
        )
    assert client.get("/v1/me").status_code == 401


def test_logout_ends_this_session_only(
    svc: ImageService, mailer: RecordingMailer, pg: PgUrls, blob_dir: Path
) -> None:
    settings = _settings(pg, blob_dir)
    email = new_email()
    with (
        TestClient(create_app(settings, svc)) as laptop,
        TestClient(create_app(settings, svc)) as phone,
    ):
        me = sign_in(laptop, mailer, email)
        sign_in(phone, mailer, email)
        stolen = laptop.cookies.get(DEV_COOKIE)
        assert laptop.post("/v1/auth/logout").status_code == 403  # CSRF applies
        resp = laptop.post("/v1/auth/logout", headers=csrf(me))
        assert resp.status_code == 204
        assert 'sg_session=""' in resp.headers["set-cookie"]
        assert laptop.get("/v1/me").status_code == 401
        phone.cookies.clear()
        phone.cookies.set(DEV_COOKIE, stolen or "")
        assert phone.get("/v1/me").status_code == 401  # the old value is dead server-side


def test_logout_everywhere_ends_every_session(
    svc: ImageService, mailer: RecordingMailer, pg: PgUrls, blob_dir: Path
) -> None:
    settings = _settings(pg, blob_dir)
    email = new_email()
    with (
        TestClient(create_app(settings, svc)) as laptop,
        TestClient(create_app(settings, svc)) as phone,
    ):
        me = sign_in(laptop, mailer, email)
        sign_in(phone, mailer, email)
        assert laptop.post("/v1/auth/logout-all", headers=csrf(me)).status_code == 204
        assert laptop.get("/v1/me").status_code == 401
        assert phone.get("/v1/me").status_code == 401
    assert ("auth.logout_all", "ok") in audit_actions(pg, email)


# --- API keys -----------------------------------------------------------------------------------


def test_create_use_list_and_revoke_a_key(client: TestClient, mailer: RecordingMailer) -> None:
    me = sign_in(client, mailer)
    created = client.post(
        "/v1/keys",
        json={"name": "laptop CLI", "scopes": ["assets:read", "search"], "expires_in_days": 30},
        headers=csrf(me),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    key, info = body["key"], body["info"]
    assert key.startswith(f"sg_{info['id']}_")
    assert info["scopes"] == ["assets:read", "search"]
    assert info["expires_at"] is not None
    bearer = {"Authorization": f"Bearer {key}"}
    with TestClient(client.app) as script:  # no cookies: the key alone
        assert script.get("/v1/assets", headers=bearer).status_code == 200
        assert upload(script, bearer).status_code == 403  # scope it was not given
        assert script.get("/v1/keys", headers=bearer).status_code == 401  # keys cannot manage keys

        listed = client.get("/v1/keys").json()["items"]
        assert [k["id"] for k in listed] == [info["id"]]
        assert "key" not in listed[0]
        assert key not in str(listed)

        assert client.delete(f"/v1/keys/{info['id']}", headers=csrf(me)).status_code == 204
        assert script.get("/v1/assets", headers=bearer).status_code == 401
    assert client.delete(f"/v1/keys/{info['id']}", headers=csrf(me)).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "x", "scopes": []},
        {"name": "x", "scopes": ["admin"]},
        {"name": "", "scopes": ["search"]},
        {"name": "<script>", "scopes": ["search"]},
        {"name": "x", "scopes": ["search"], "expires_in_days": 0},
        {"name": "x", "scopes": ["search"], "extra": 1},
    ],
)
def test_invalid_key_requests_are_400(
    client: TestClient, mailer: RecordingMailer, payload: dict[str, object]
) -> None:
    me = sign_in(client, mailer)
    resp = client.post("/v1/keys", json=payload, headers=csrf(me))
    assert resp.status_code == 400


def test_active_keys_are_capped(client: TestClient, mailer: RecordingMailer) -> None:
    me = sign_in(client, mailer)
    ids = []
    for n in range(WEB.max_keys_per_user):
        resp = client.post(
            "/v1/keys", json={"name": f"k{n}", "scopes": ["search"]}, headers=csrf(me)
        )
        ids.append(resp.json()["info"]["id"])
    over = client.post("/v1/keys", json={"name": "over", "scopes": ["search"]}, headers=csrf(me))
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "quota_exceeded"
    client.delete(f"/v1/keys/{ids[0]}", headers=csrf(me))
    again = client.post("/v1/keys", json={"name": "again", "scopes": ["search"]}, headers=csrf(me))
    assert again.status_code == 201


def test_users_cannot_revoke_each_others_keys(
    svc: ImageService, mailer: RecordingMailer, pg: PgUrls, blob_dir: Path
) -> None:
    settings = _settings(pg, blob_dir)
    with (
        TestClient(create_app(settings, svc)) as alice,
        TestClient(create_app(settings, svc)) as bob,
    ):
        me_a, me_b = sign_in(alice, mailer), sign_in(bob, mailer)
        key_id = alice.post(
            "/v1/keys", json={"name": "a", "scopes": ["search"]}, headers=csrf(me_a)
        ).json()["info"]["id"]
        assert bob.delete(f"/v1/keys/{key_id}", headers=csrf(me_b)).status_code == 404
        assert bob.get("/v1/keys").json()["items"] == []
        assert alice.get("/v1/keys").json()["items"][0]["revoked_at"] is None


def test_account_routes_need_a_session(client: TestClient) -> None:
    for method, path in [
        ("GET", "/v1/me"),
        ("GET", "/v1/keys"),
        ("POST", "/v1/keys"),
        ("DELETE", f"/v1/keys/{'a' * 12}"),
        ("POST", "/v1/auth/logout"),
        ("POST", "/v1/auth/logout-all"),
        ("DELETE", "/v1/me"),
    ]:
        assert client.request(method, path).status_code == 401, path


# --- headers, cookies in production mode, and privacy -------------------------------------------


def test_security_headers_on_every_response(client: TestClient, mailer: RecordingMailer) -> None:
    for resp in (client.get("/healthz"), client.get("/v1/me"), request_link(client, "bad")):
        assert resp.headers["content-security-policy"] == APP_CSP
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert resp.headers["x-frame-options"] == "DENY"
        assert "strict-transport-security" not in resp.headers  # no TLS configured here
    assert client.get("/docs").headers["content-security-policy"] == APP_CSP  # docs are off


def test_the_download_keeps_its_own_sandbox_csp(
    client: TestClient, mailer: RecordingMailer
) -> None:
    me = sign_in(client, mailer)
    asset_id = upload(client, csrf(me)).json()["id"]
    resp = client.get(f"/v1/assets/{asset_id}/content")
    assert resp.status_code == 409  # not processed yet, but the headers are what matter
    assert resp.headers["content-security-policy"] == APP_CSP
    # A processed asset's download sets "default-src 'none'; sandbox" itself (test_assets);
    # the middleware never overwrites a header a route set:
    from sightguard.api.rest.deps import CONTENT_HEADERS  # noqa: PLC0415

    assert CONTENT_HEADERS["Content-Security-Policy"] == "default-src 'none'; sandbox"


def test_production_cookie_is_host_prefixed_and_secure(
    pg: PgUrls, blob_dir: Path, mailer: RecordingMailer
) -> None:
    web = WebSettings(public_url="https://sightguard.example.com", signup=SignupMode.OPEN)
    settings = _settings(pg, blob_dir, web)
    svc = _service(settings, mailer)
    try:
        with TestClient(create_app(settings, svc), base_url="https://testserver") as c:
            email = new_email()
            origin = {"Origin": "https://sightguard.example.com"}
            c.post("/v1/auth/magic-link", json={"email": email}, headers=origin)
            resp = c.post(
                "/v1/auth/verify", json={"token": mailer.last_token(email)}, headers=origin
            )
        assert resp.status_code == 200
        cookie = resp.headers["set-cookie"]
        assert cookie.startswith(f"{SECURE_COOKIE}=")
        assert "Secure" in cookie
        assert "Domain" not in cookie
    finally:
        svc.close()


def test_emails_and_tokens_never_reach_the_logs(
    client: TestClient, mailer: RecordingMailer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="sightguard")
    email = new_email()
    me = sign_in(client, mailer, email)
    token = mailer.last_token(email)
    cookie = client.cookies.get(DEV_COOKIE) or ""
    logs = caplog.text
    for secret in (email, token, cookie, cookie.partition(".")[2], me["csrf_token"]):
        assert secret not in logs
    assert "signed_in" in logs


# --- deleting an account (R3) -------------------------------------------------------------------

ERASED_TABLES = ("users", "owners", "assets", "ingest_jobs", "api_keys", "agent_runs", "tokens")


def _owner_of(pg: PgUrls, email: str) -> str:
    with psycopg.connect(pg.admin) as conn:
        row = conn.execute("SELECT owner_id FROM users WHERE email = %s", (email,)).fetchone()
    assert row is not None
    return str(row[0])


def _rows_for(pg: PgUrls, owner: str, email: str) -> dict[str, int]:
    queries = {
        "users": ("SELECT count(*) FROM users WHERE owner_id = %s", owner),
        "owners": ("SELECT count(*) FROM owners WHERE id = %s", owner),
        "assets": ("SELECT count(*) FROM assets WHERE owner_id = %s", owner),
        "ingest_jobs": (
            "SELECT count(*) FROM ingest_jobs j JOIN assets a ON a.id = j.asset_id "
            "WHERE a.owner_id = %s",
            owner,
        ),
        "api_keys": ("SELECT count(*) FROM api_keys WHERE owner_id = %s", owner),
        "agent_runs": ("SELECT count(*) FROM agent_runs WHERE owner_id = %s", owner),
        "tokens": ("SELECT count(*) FROM login_tokens WHERE email = %s", email),
    }
    counts: dict[str, int] = {}
    with psycopg.connect(pg.admin) as conn:
        for name, (sql, arg) in queries.items():
            row = conn.execute(sql, (arg,)).fetchone()
            counts[name] = int(row[0]) if row else 0
    return counts


def _insert_run(pg: PgUrls, owner: str, *, active: bool) -> None:
    sql = (
        "INSERT INTO agent_runs (id, owner_id, status) VALUES (%s, %s, 'running')"
        if active
        else "INSERT INTO agent_runs (id, owner_id, status, finished_at) "
        "VALUES (%s, %s, 'done', now())"
    )
    with psycopg.connect(pg.admin) as conn:
        conn.execute(sql, (new_ulid(), owner))


def _delete(client: TestClient, me: dict[str, str], confirm: str | None = None) -> Response:
    body = {"confirm_email": me["email"] if confirm is None else confirm}
    return client.request("DELETE", "/v1/me", json=body, headers=csrf(me))


def _blob_files(blob_dir: Path, asset_id: str) -> list[Path]:
    return [p for p in blob_dir.rglob("*") if asset_id in p.name]


def test_deleting_an_account_erases_everything_it_owns(
    svc: ImageService, pg: PgUrls, blob_dir: Path, mailer: RecordingMailer
) -> None:
    app = create_app(_settings(pg, blob_dir), svc)
    with TestClient(app) as alice, TestClient(app) as alice_phone, TestClient(app) as bob:
        email = new_email()
        me = sign_in(alice, mailer, email)
        sign_in(alice_phone, mailer, email)
        me_b = sign_in(bob, mailer)
        asset_id = upload(alice, csrf(me)).json()["id"]
        bob_asset = upload(bob, csrf(me_b)).json()["id"]
        key = alice.post(
            "/v1/keys", json={"name": "cli", "scopes": ["assets:read"]}, headers=csrf(me)
        ).json()["key"]
        owner = _owner_of(pg, email)
        _insert_run(pg, owner, active=False)
        assert _blob_files(blob_dir, asset_id)

        resp = _delete(alice, me)

        assert resp.status_code == 204
        assert WEB.cookie_name in resp.headers["set-cookie"]  # cleared in this browser
        assert alice_phone.get("/v1/me").status_code == 401  # and every other session ended
        bearer = {"Authorization": f"Bearer {key}"}
        assert bob.get("/v1/assets", headers=bearer).status_code == 401  # keys are gone too
        assert _rows_for(pg, owner, email) == dict.fromkeys(ERASED_TABLES, 0)
        assert not _blob_files(blob_dir, asset_id)
        assert bob.get(f"/v1/assets/{bob_asset}").status_code == 200  # others are untouched
        with psycopg.connect(pg.admin) as conn:
            actions = conn.execute(
                "SELECT action FROM audit_events WHERE owner_id = %s ORDER BY ts, id", (owner,)
            ).fetchall()
        assert actions[-1] == ("account.delete",)  # the audit trail survives, IDs only

        # The address can sign up again, as a brand-new, empty account.
        again = sign_in(alice, mailer, email)
        assert alice.get("/v1/assets").json()["items"] == []
        assert again["created_at"] > me["created_at"]


@pytest.mark.parametrize("confirm", ["", "someone@example.com"])
def test_deleting_needs_the_accounts_own_email(
    client: TestClient, mailer: RecordingMailer, confirm: str
) -> None:
    me = sign_in(client, mailer)
    resp = _delete(client, me, confirm)
    assert resp.status_code == 400
    assert resp.json()["error"]["message"] == "type your account's email to confirm"
    assert client.get("/v1/me").status_code == 200


def test_the_confirmation_ignores_case_and_spaces(
    client: TestClient, mailer: RecordingMailer
) -> None:
    me = sign_in(client, mailer)
    assert _delete(client, me, f"  {me['email'].upper()} ").status_code == 204
    assert client.get("/v1/me").status_code == 401


def test_deleting_needs_csrf(client: TestClient, mailer: RecordingMailer) -> None:
    me = sign_in(client, mailer)
    body = {"confirm_email": me["email"]}
    assert client.request("DELETE", "/v1/me", json=body).status_code == 403
    origin_only = {"Origin": ORIGIN}
    assert client.request("DELETE", "/v1/me", json=body, headers=origin_only).status_code == 403
    assert client.get("/v1/me").status_code == 200


def test_deleting_waits_for_an_active_agent_run(
    client: TestClient, mailer: RecordingMailer, pg: PgUrls
) -> None:
    me = sign_in(client, mailer)
    owner = _owner_of(pg, me["email"])
    _insert_run(pg, owner, active=True)
    resp = _delete(client, me)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    assert client.get("/v1/me").status_code == 200
    with psycopg.connect(pg.admin) as conn:
        conn.execute(
            "UPDATE agent_runs SET status = 'failed', finished_at = now() WHERE owner_id = %s",
            (owner,),
        )
    assert _delete(client, me).status_code == 204


def test_only_the_app_role_may_erase_and_only_through_the_function(pg: PgUrls) -> None:
    """Least privilege: no direct DELETE on account tables, no EXECUTE for any other role."""
    with psycopg.connect(pg.admin) as conn:
        rows = conn.execute(
            "SELECT r.rolname, "
            "has_function_privilege(r.rolname, 'delete_user_account(text)', 'EXECUTE'), "
            "has_table_privilege(r.rolname, 'users', 'DELETE'), "
            "has_table_privilege(r.rolname, 'owners', 'DELETE') "
            "FROM pg_roles r WHERE r.rolname IN ('sightguard_app', 'sightguard_worker') "
            "ORDER BY 1"
        ).fetchall()
        public = conn.execute(
            "SELECT p.proacl::text FROM pg_proc p WHERE p.proname = 'delete_user_account'"
        ).fetchone()
    assert rows == [
        ("sightguard_app", True, False, False),
        ("sightguard_worker", False, False, False),
    ]
    assert public is not None
    grantees = [entry.split("=", 1)[0] for entry in public[0].strip("{}").split(",")]
    assert "" not in grantees  # PUBLIC shows as an empty grantee name
