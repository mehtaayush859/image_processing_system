"""Request credentials for the REST API: an API key (Bearer) or a web session cookie (M10).

Precedence is explicit: a request that sends ``Authorization`` is judged by its key alone and any
cookie is ignored, so CLI, MCP and script behaviour is unchanged. Only a request without that
header is judged by the session cookie, and if it changes state (POST/PUT/PATCH/DELETE) it must
also pass the CSRF check: an ``Origin`` equal to the site's own, and the session's CSRF token.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Final

from fastapi import Depends, Request

from sightguard.accounts.service import AccountService, WebSession
from sightguard.auth import Principal
from sightguard.auth import Scope as KeyScope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.service import ImageService

TRANSPORT: Final = "rest"
CSRF_HEADER: Final = "x-csrf-token"
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})

# Served image bytes are a download, never something the browser should render or sniff.
CONTENT_HEADERS: Final = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cache-Control": "private, no-store",
}


def image_service(request: Request) -> ImageService:
    svc: ImageService = request.app.state.service
    return svc


def client_ip(request: Request) -> str | None:
    # The TCP peer, or with trusted_proxies set, the address a listed proxy forwarded: never a
    # client's own X-Forwarded-For value.
    return request.client.host if request.client else None


def accounts(request: Request) -> AccountService:
    svc = image_service(request).accounts
    if svc is None:  # pragma: no cover  (account routes are mounted only with accounts)
        raise SightGuardError(ErrorCode.UNAVAILABLE, "accounts are not enabled")
    return svc


def check_origin(request: Request, accounts: AccountService) -> None:
    """Refuse a browser request sent from another site (CSRF, login CSRF).

    Browsers always send ``Origin`` on cross-site POSTs and on same-origin fetch POSTs."""
    expected = accounts.settings.origin
    if expected is None or request.headers.get("origin") != expected:
        raise SightGuardError(ErrorCode.PERMISSION_DENIED, "request origin not allowed")


def _session_cookie(request: Request, svc: ImageService) -> str | None:
    if svc.accounts is None:
        return None
    return request.cookies.get(svc.accounts.settings.cookie_name)


def _web_session(request: Request, svc: ImageService, scope: KeyScope | None) -> WebSession | None:
    """The request's session, after the CSRF check for unsafe methods; None without a cookie."""
    cookie = _session_cookie(request, svc)
    if cookie is None or svc.accounts is None:
        return None
    session = svc.authorize_session(cookie, scope, TRANSPORT, client_ip(request))
    if request.method not in SAFE_METHODS:
        check_origin(request, svc.accounts)
        svc.accounts.check_csrf(session, request.headers.get(CSRF_HEADER))
    return session


def require_scope(scope: KeyScope) -> Callable[[Request], Principal]:
    """Dependency factory: authenticate the caller (key or session) and require one scope."""

    def dependency(request: Request) -> Principal:
        svc = image_service(request)
        authorization = request.headers.get("authorization")
        if authorization is None:
            session = _web_session(request, svc, scope)
            if session is not None:
                return session.principal
        return svc.authorize(authorization, scope, TRANSPORT, client_ip(request))

    return dependency


def require_session(request: Request) -> WebSession:
    """Account routes: a signed-in browser session only. API keys cannot manage accounts or
    mint more keys, so a leaked key cannot entrench itself."""
    svc = image_service(request)
    session = _web_session(request, svc, None)
    if session is None:
        raise SightGuardError(ErrorCode.UNAUTHENTICATED, "not signed in")
    return session


def require_browser_session(request: Request) -> WebSession:
    """Web agent routes (M12, D68): a signed-in browser session, never an API key. Approvals
    must come from a person at the page, not from a script that holds a key."""
    if "authorization" in request.headers:
        raise SightGuardError(
            ErrorCode.PERMISSION_DENIED, "the agent is available to signed-in browser sessions only"
        )
    return require_session(request)


TransformCaller = Annotated[Principal, Depends(require_scope(KeyScope.TRANSFORM))]
AssetReader = Annotated[Principal, Depends(require_scope(KeyScope.ASSETS_READ))]
AssetWriter = Annotated[Principal, Depends(require_scope(KeyScope.ASSETS_WRITE))]
Searcher = Annotated[Principal, Depends(require_scope(KeyScope.SEARCH))]
Asker = Annotated[Principal, Depends(require_scope(KeyScope.ASK))]
SignedIn = Annotated[WebSession, Depends(require_session)]
BrowserSession = Annotated[WebSession, Depends(require_browser_session)]
