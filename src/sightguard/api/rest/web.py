"""The web app's side of the REST API (M10): account routes, security headers, and the SPA.

Account routes live under ``/v1/auth``, ``/v1/me`` and ``/v1/keys``. Sign-in routes are public
but rate limited and Origin-checked; the rest need a browser session (see ``deps``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import FileResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sightguard.accounts.service import AccountService, WebSession
from sightguard.api.rest.deps import (
    TRANSPORT,
    SignedIn,
    accounts,
    check_origin,
    client_ip,
    image_service,
)
from sightguard.api.rest.schemas import (
    AuthConfigOut,
    CreatedKeyOut,
    DeleteAccountIn,
    KeyIn,
    KeyListOut,
    KeyOut,
    MagicLinkIn,
    MagicLinkOut,
    MeOut,
    VerifyIn,
)
from sightguard.auth import Scope as KeyScope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.storage.accounts import KeyInfo

AUTH_PUBLIC_PATHS: Final = frozenset({"/v1/auth/config", "/v1/auth/magic-link", "/v1/auth/verify"})
# The app's own bundle, fonts and images only; blob: for images fetched with the session cookie.
APP_CSP: Final = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
_DOCS_PATHS: Final = frozenset({"/docs", "/docs/oauth2-redirect", "/openapi.json"})
_BASE_HEADERS: Final = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
)
HSTS: Final = (b"strict-transport-security", b"max-age=63072000; includeSubDomains")


class SecurityHeadersMiddleware:
    """Add browser hardening headers to every response, never overwriting one a route set
    (the image download keeps its own sandbox CSP). With ``docs`` on, the API docs pages get no
    CSP: Swagger UI loads its scripts from a CDN."""

    def __init__(self, app: ASGIApp, *, hsts: bool, docs: bool) -> None:
        self.app = app
        self.hsts = hsts
        self.csp_exempt = _DOCS_PATHS if docs else frozenset[str]()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = list(_BASE_HEADERS)
        if scope["path"] not in self.csp_exempt:
            extra.append((b"content-security-policy", APP_CSP.encode()))
        if self.hsts:
            extra.append(HSTS)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [(n, v) for n, v in extra if n not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _key_out(info: KeyInfo) -> KeyOut:
    return KeyOut(
        id=info.id,
        name=info.name,
        scopes=sorted(s.value for s in info.scopes),
        created_at=info.created_at,
        expires_at=info.expires_at,
        revoked_at=info.revoked_at,
    )


def _me(svc: AccountService, session: WebSession) -> MeOut:
    return MeOut(
        email=session.user.email,
        created_at=session.user.created_at,
        session_expires_at=session.expires_at,
        csrf_token=svc.csrf_token(session),
        scopes=sorted(s.value for s in session.principal.scopes),
    )


def _clear_cookie(response: Response, svc: AccountService) -> None:
    web = svc.settings
    response.delete_cookie(
        web.cookie_name, path="/", secure=web.cookie_secure, httponly=True, samesite="lax"
    )


def account_routes(v1: APIRouter) -> None:
    @v1.get("/auth/config", response_model=AuthConfigOut, tags=["account"])
    def auth_config(request: Request) -> AuthConfigOut:
        """Who may sign up (`open` or `invite`) and the operator's contact address, for the
        sign-in and policy pages. Public: it holds nothing about any user."""
        web = accounts(request).settings
        return AuthConfigOut(signup=web.signup.value, contact_email=web.contact_email)

    @v1.post("/auth/magic-link", status_code=202, response_model=MagicLinkOut, tags=["account"])
    def request_link(request: Request, body: MagicLinkIn) -> MagicLinkOut:
        """Email a one-time sign-in link, or in invite mode (no account, no invite) a note that
        access was requested. The answer is the same for every address; the first sign-in
        creates the account. 503 `unavailable` when email is not set up."""
        svc = accounts(request)
        image_service(request).limit_ip(client_ip(request), TRANSPORT)
        check_origin(request, svc)
        svc.request_link(body.email, TRANSPORT, client_ip(request))
        return MagicLinkOut()

    @v1.post("/auth/verify", response_model=MeOut, tags=["account"])
    def verify(request: Request, response: Response, body: VerifyIn) -> MeOut:
        """Exchange the link's token for a session cookie (HttpOnly). 401 if the link is
        invalid, used or expired."""
        svc = accounts(request)
        image_service(request).limit_ip(client_ip(request), TRANSPORT)
        check_origin(request, svc)
        issued = svc.verify(body.token, TRANSPORT, client_ip(request))
        web = svc.settings
        response.set_cookie(
            web.cookie_name,
            issued.cookie_value,
            max_age=web.session_days * 86_400,
            path="/",
            secure=web.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        return _me(svc, issued.session)

    @v1.post("/auth/logout", status_code=204, response_class=Response, tags=["account"])
    def logout(request: Request, session: SignedIn) -> Response:
        svc = accounts(request)
        svc.logout(session, TRANSPORT, client_ip(request))
        response = Response(status_code=204)
        _clear_cookie(response, svc)
        return response

    @v1.post("/auth/logout-all", status_code=204, response_class=Response, tags=["account"])
    def logout_everywhere(request: Request, session: SignedIn) -> Response:
        """End every session of this account, on every device."""
        svc = accounts(request)
        svc.logout_everywhere(session, TRANSPORT, client_ip(request))
        response = Response(status_code=204)
        _clear_cookie(response, svc)
        return response

    @v1.get("/me", response_model=MeOut, tags=["account"])
    def me(request: Request, session: SignedIn) -> MeOut:
        """The signed-in user, and the CSRF token to send as `X-CSRF-Token`."""
        return _me(accounts(request), session)

    @v1.delete("/me", status_code=204, response_class=Response, tags=["account"])
    def delete_account(request: Request, session: SignedIn, body: DeleteAccountIn) -> Response:
        """Delete your account for good: images, scan results, API keys, sessions and agent
        runs. Send your email as `confirm_email`. 409 `conflict` while an agent run is active."""
        svc = accounts(request)
        images = image_service(request)
        if images.assets is None:  # pragma: no cover  (accounts exist only in storage mode)
            raise SightGuardError(ErrorCode.UNAVAILABLE, "storage is not enabled")
        svc.delete_account(
            session, body.confirm_email, images.assets.blobs, TRANSPORT, client_ip(request)
        )
        if images.agent is not None:
            images.agent.forget_owner(session.user.owner_id)
        response = Response(status_code=204)
        _clear_cookie(response, svc)
        return response

    @v1.get("/keys", response_model=KeyListOut, tags=["account"])
    def list_keys(request: Request, session: SignedIn) -> KeyListOut:
        """Your API keys (for the CLI and MCP), newest first. Secrets are never shown again."""
        return KeyListOut(items=[_key_out(k) for k in accounts(request).list_keys(session)])

    @v1.post("/keys", status_code=201, response_model=CreatedKeyOut, tags=["account"])
    def create_key(request: Request, session: SignedIn, body: KeyIn) -> CreatedKeyOut:
        """Create a key with some of your scopes. `key` is shown once: store it safely."""
        created = accounts(request).create_key(
            session,
            body.name,
            frozenset(KeyScope(s) for s in body.scopes),
            body.expires_in_days,
            TRANSPORT,
            client_ip(request),
        )
        return CreatedKeyOut(key=created.key, info=_key_out(created.info))

    @v1.delete("/keys/{key_id}", status_code=204, response_class=Response, tags=["account"])
    def revoke_key(request: Request, session: SignedIn, key_id: str) -> Response:
        accounts(request).revoke_key(session, key_id, TRANSPORT, client_ip(request))
        return Response(status_code=204)


def mount_web_app(app: FastAPI, static_dir: Path) -> None:
    """Serve the built single-page app: real files when they exist, else ``index.html`` so client
    routes (``/library``, ``/assets/<id>``) load. ``/v1/*`` never falls through to the app."""
    root = static_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise ValueError(f"web.static_dir has no index.html: {root}")

    @app.get("/{path:path}", include_in_schema=False)
    def web_app(path: str) -> Response:
        if path == "v1" or path.startswith("v1/"):
            raise SightGuardError(ErrorCode.NOT_FOUND, "no such API route")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            # Vite fingerprints everything under assets/, so those names never change content.
            immutable = candidate.is_relative_to(root / "assets")
            cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
