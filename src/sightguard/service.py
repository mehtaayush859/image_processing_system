"""Transport-agnostic application service shared by REST and gRPC (one behaviour, two APIs).

``authorize`` (API key) and ``authorize_session`` (web cookie, M10) are the front doors for every
protected call. Both run the same steps:

1. per-IP rate limit (before any credential work, so brute force and audit writes are bounded),
2. authenticate the credential (env list or Postgres for keys; the sessions table for cookies),
3. check the scope (deny by default),
4. per-credential rate limit.

Denials are logged and, in storage mode, written to the audit log (SR-42).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from sightguard.accounts.mail import SmtpMailer
from sightguard.accounts.service import AccountService, WebSession
from sightguard.agent.runs import AgentRuns
from sightguard.agent.service_api import ServiceImageApi
from sightguard.assets import AssetService, audit_ip
from sightguard.auth import ApiKeyRecord, KeyLookup, KeyStore, Principal, Scope
from sightguard.config import Settings
from sightguard.errors import ErrorCode, RateLimitedError, SightGuardError
from sightguard.imaging import TransformResult, TransformSpec
from sightguard.llm.factory import build_provider
from sightguard.llm.provider import LlmProvider
from sightguard.logs import log_event
from sightguard.rag.service import RagService
from sightguard.ratelimit import RateLimiter
from sightguard.sandbox import Sandbox
from sightguard.search.service import SearchService, load_text_embedder
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.migrate import check_current
from sightguard.storage.repositories import AuditEvent, KeyRepository
from sightguard.telemetry.metrics import AUTH_DENIED, RATE_LIMITED

UNKNOWN_CLIENT = "unknown"


def _key_lookup(db: Database) -> KeyLookup:
    """Read the key on every request, so revocation takes effect immediately (no cache)."""

    def lookup(key_id: str) -> ApiKeyRecord | None:
        with db.transaction() as conn:
            return KeyRepository(conn).find(key_id)

    return lookup


class ImageService:
    def __init__(self, settings: Settings, sandbox: Sandbox | None = None) -> None:
        self.limits = settings.limits
        self.sandbox = sandbox or Sandbox(settings.limits)
        rl = settings.rate_limits
        self.ip_limiter = RateLimiter(rl.ip_per_minute, rl.ip_burst)
        self.key_limiter = RateLimiter(rl.key_per_minute, rl.key_burst)
        pepper = settings.api_key_pepper.get_secret_value()
        self.db: Database | None = None
        self.assets: AssetService | None = None
        self.search: SearchService | None = None
        self.rag: RagService | None = None
        self.accounts: AccountService | None = None
        self.agent: AgentRuns | None = None  # M12 web agent: see ``start_agent``
        self._settings = settings
        self._provider: LlmProvider | None = None
        if settings.database_url is None or settings.blob_dir is None:
            self.keys = KeyStore.from_records(pepper, settings.api_keys)
            return
        # Before the pool opens: a tampered or missing model stops start-up (SR-51).
        text_embedder = load_text_embedder(settings.search)
        db = Database(settings.database_url.get_secret_value(), pool_size=settings.db_pool_size)
        db.open()
        ready = False
        try:
            with db.transaction() as conn:
                check_current(conn)  # refuse to serve on a stale or newer schema
            ready = True
        finally:
            if not ready:
                db.close()
        self.db = db
        self.keys = KeyStore(pepper, _key_lookup(db))
        self.assets = AssetService(
            db, AssetBlobs.local(settings.blob_dir), settings.max_assets_per_owner
        )
        self.search = SearchService(self.assets, settings.search, text_embedder)
        self._provider = build_provider(settings.llm)  # one client, for Ask and the agent
        self.rag = RagService(
            self.assets, self.search, self._provider, settings.rag, settings.llm.max_output_tokens
        )
        mailer = SmtpMailer(settings.mail) if settings.mail.host else None
        self.accounts = AccountService(db, settings.web, mailer, pepper)

    def start_agent(self) -> AgentRuns | None:
        """Start the web agent (storage mode only; idempotent). Only the REST server calls this:
        agent runs live in one process's memory, and starting marks runs a previous process left
        open as failed, so a second process (gRPC) must not start it too."""
        if self.agent is None and self.db is not None and self.assets is not None:
            self.agent = AgentRuns(
                self.db,
                self.assets,
                lambda caller: ServiceImageApi(self, caller),
                provider=self._provider if self._settings.agent.enabled else None,
                settings=self._settings.agent,
                max_output_tokens=self._settings.llm.max_output_tokens,
            )
        return self.agent

    def close(self) -> None:
        if self.agent is not None:
            self.agent.close()
        if self.db is not None:
            self.db.close()

    def _limit(self, limiter: RateLimiter, key: str, kind: str, transport: str) -> None:
        try:
            limiter.acquire(key)
        except RateLimitedError:
            log_event("rate_limited", logging.WARNING, transport=transport, limit=kind)
            RATE_LIMITED.labels(transport, kind).inc()
            raise

    def limit_ip(self, client_ip: str | None, transport: str) -> None:
        """The per-IP limit alone, for unauthenticated routes (sign-in)."""
        self._limit(self.ip_limiter, client_ip or UNKNOWN_CLIENT, "ip", transport)

    def authorize(
        self,
        authorization: str | None,
        scope: Scope,
        transport: str,
        client_ip: str | None = None,
    ) -> Principal:
        """Rate-limit, authenticate an API key and check one scope. Headers are never logged."""
        return self._authorize(
            lambda: self.keys.authenticate(authorization), scope, transport, client_ip
        )

    def authorize_session(
        self,
        cookie_value: str,
        scope: Scope | None,
        transport: str,
        client_ip: str | None = None,
    ) -> WebSession:
        """The same front door for a web session cookie. ``scope=None``: account routes, which
        need a signed-in user but no data scope."""
        accounts = self.accounts
        if accounts is None:
            raise SightGuardError(ErrorCode.UNAUTHENTICATED, "not signed in")
        sessions: list[WebSession] = []

        def authenticate() -> Principal:
            sessions.append(accounts.authenticate(cookie_value))
            return sessions[0].principal

        self._authorize(authenticate, scope, transport, client_ip)
        return sessions[0]

    def _authorize(
        self,
        authenticate: Callable[[], Principal],
        scope: Scope | None,
        transport: str,
        client_ip: str | None,
    ) -> Principal:
        self.limit_ip(client_ip, transport)
        principal: Principal | None = None
        try:
            principal = authenticate()
            if scope is not None:
                principal.require(scope)
        except SightGuardError as err:
            log_event("auth_denied", logging.WARNING, transport=transport, code=err.code)
            AUTH_DENIED.labels(transport, err.code.value).inc()
            if self.assets is not None and err.code is not ErrorCode.UNAVAILABLE:
                self.assets.record(
                    AuditEvent(
                        action="auth.denied",
                        outcome=err.code,
                        transport=transport,
                        key_id=principal.key_id if principal else None,
                        owner_id=principal.owner_id if principal else None,
                        client_ip=audit_ip(client_ip),
                    )
                )
            raise
        self._limit(self.key_limiter, principal.key_id, "key", transport)
        return principal

    def transform(
        self, principal: Principal, data: bytes, spec: TransformSpec, transport: str
    ) -> TransformResult:
        principal.require(Scope.TRANSFORM)
        started = time.perf_counter()
        code = "ok"
        try:
            return self.sandbox.run(data, spec)
        except SightGuardError as err:
            code = err.code
            raise
        finally:
            log_event(
                "transform",
                transport=transport,
                key_id=principal.key_id,
                ops=",".join(type(op).__name__.lower() for op in spec.ops),
                bytes_in=len(data),
                code=code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
