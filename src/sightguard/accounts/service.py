"""Account use cases: sign-in by emailed link, sessions, CSRF tokens and user-managed API keys.

Sign-in link
    A 256-bit token, stored only as its SHA-256, single use, valid for ``link_minutes``. The link
    puts it in the URL fragment, so it never reaches server logs or ``Referer`` headers; the page
    POSTs it to ``verify``. The request route answers the same way for every address (no account
    enumeration); a first verified sign-in creates the account.

Who may sign up (``web.signup``)
    ``open``: anyone who receives a link. ``invite``: a link goes only to an existing account or
    an invited address; any other address gets an "access requested" email instead and is
    recorded for the operator. ``verify`` checks again and consumes the invite in the account's
    own transaction, so an invite withdrawn after the link was sent creates nothing.

Session
    The cookie value is ``<session ULID>.<secret>``; only ``sha256(secret)`` is stored and it is
    compared in constant time, with a decoy digest for unknown IDs. A session grants the fixed
    ``WEB_SCOPES`` to the user's owner, so every existing owner filter, quota and audit applies.

CSRF
    State-changing cookie requests must echo ``HMAC(pepper, session id)``, which only a page that
    read ``/v1/me`` (same origin) can know. Bearer-key requests carry no ambient credential and
    are exempt; that check lives in the REST layer.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import psycopg

from sightguard.accounts import messages
from sightguard.accounts.mail import Mailer
from sightguard.accounts.settings import SignupMode, WebSettings
from sightguard.assets import audit_ip
from sightguard.auth import Principal, Scope, generate_key
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid, new_ulid
from sightguard.logs import log_event
from sightguard.ratelimit import RateLimiter
from sightguard.storage.access import AccessRequestRepository, InviteRepository
from sightguard.storage.accounts import (
    KeyInfo,
    LoginTokenRepository,
    SessionRepository,
    UserKeyRepository,
    UserRecord,
    UserRepository,
)
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.db import Database
from sightguard.storage.repositories import AuditEvent, AuditRepository

WEB_SCOPES: Final = frozenset(
    {Scope.TRANSFORM, Scope.ASSETS_READ, Scope.ASSETS_WRITE, Scope.SEARCH, Scope.ASK}
)
SESSION_KEY_PREFIX: Final = "web:"
MAX_EMAIL_LENGTH: Final = 254
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_EMAIL_RE: Final = re.compile(rf"[a-z0-9.!#$%&'*+/=?^_`{{|}}~-]{{1,64}}@{_LABEL}(?:\.{_LABEL})+")
_TOKEN_RE: Final = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)
_KEY_NAME_RE: Final = re.compile(r"[A-Za-z0-9 _.-]{1,40}")
_DECOY_DIGEST: Final = "0" * 64
INVALID_LINK: Final = "sign-in link is invalid or expired"
NOT_INVITED: Final = "this address is not invited: request access from the sign-in page"


def normalize_email(raw: str) -> str:
    """Trim and lowercase an address, or raise ``INVALID_REQUEST``. ASCII addresses only."""
    email = raw.strip().lower()
    if len(email) > MAX_EMAIL_LENGTH or not _EMAIL_RE.fullmatch(email):
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "enter a valid email address")
    return email


def _sha256(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _hourly(per_hour: int) -> RateLimiter:
    """``per_hour`` tokens a burst, refilled evenly over the hour."""
    return RateLimiter(per_hour / 60.0, per_hour)


@dataclass(frozen=True, slots=True)
class WebSession:
    """An authenticated browser session."""

    id: str
    user: UserRecord
    expires_at: datetime

    @property
    def principal(self) -> Principal:
        return Principal(f"{SESSION_KEY_PREFIX}{self.id}", WEB_SCOPES, self.user.owner_id)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new session: the cookie value is returned once and never stored."""

    session: WebSession
    cookie_value: str
    created_account: bool


@dataclass(frozen=True, slots=True)
class CreatedKey:
    key: str  # shown to the user once
    info: KeyInfo


class AccountService:
    def __init__(
        self,
        db: Database,
        web: WebSettings,
        mailer: Mailer | None,
        pepper: str,
    ) -> None:
        self._db = db
        self._web = web
        self._mailer = mailer
        self._pepper_text = pepper
        self._pepper = pepper.encode()
        self._email_limiter = _hourly(web.links_per_email_per_hour)
        self._ip_link_limiter = _hourly(web.links_per_ip_per_hour)
        self._link_limiter = _hourly(web.links_per_hour)

    @property
    def settings(self) -> WebSettings:
        return self._web

    # --- sign-in -------------------------------------------------------------------------------

    def request_link(self, raw_email: str, transport: str, client_ip: str | None) -> None:
        """Email a one-time sign-in link, or (invite mode, no account or invite) an "access
        requested" note. The caller's answer is the same either way: only the inbox differs."""
        if self._mailer is None or self._web.public_url is None:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "sign-in by email is not enabled")
        email = normalize_email(raw_email)
        self._ip_link_limiter.acquire(client_ip or "unknown")
        # Keyed by a digest, so the limiter's memory never holds addresses.
        self._email_limiter.acquire(_sha256(email))
        self._link_limiter.acquire("all")
        site = self._web.public_url
        token = secrets.token_urlsafe(32)
        expires = _now() + timedelta(minutes=self._web.link_minutes)
        with self._db.transaction() as conn:
            if self._may_sign_in(conn, email):
                LoginTokenRepository(conn).insert(_sha256(token), email, expires)
                action = "auth.link"
                message = messages.sign_in_link(
                    f"{site.rstrip('/')}/auth/verify#token={token}", self._web.link_minutes
                )
            else:
                AccessRequestRepository(conn).record(email)
                action = "auth.access_request"
                message = messages.access_requested(site, self._web.contact_email)
            AuditRepository(conn).insert(
                AuditEvent(action, "ok", transport, client_ip=audit_ip(client_ip))
            )
        self._mailer.send(email, message.subject, message.body)

    def _may_sign_in(self, conn: psycopg.Connection, email: str) -> bool:
        """True if ``email`` should get a link: open sign-up, an existing account or an invite."""
        if self._web.signup is SignupMode.OPEN:
            return True
        return UserRepository(conn).find_by_email(email) is not None or InviteRepository(
            conn
        ).exists(email)

    def _user_for_sign_in(self, conn: psycopg.Connection, email: str) -> tuple[UserRecord, bool]:
        """The account for a verified ``email``: existing, or created now when sign-up allows it.

        In invite mode a new account needs the invite, which is deleted in this transaction. If a
        concurrent first sign-in used the invite a moment earlier, its account is found instead.
        Raises ``PERMISSION_DENIED`` when the address is neither a user nor invited."""
        users = UserRepository(conn)
        existing = users.find_by_email(email)
        if existing is not None:
            return existing, False
        if self._web.signup is SignupMode.INVITE and not InviteRepository(conn).consume(email):
            raced = users.find_by_email(email)
            if raced is None:
                raise SightGuardError(ErrorCode.PERMISSION_DENIED, NOT_INVITED)
            return raced, False
        return users.get_or_create(email)

    def verify(self, token: str, transport: str, client_ip: str | None) -> IssuedSession:
        """Consume a sign-in token and start a session, creating the account on first use.

        401 for an invalid, used or expired link; 403 when the address is not invited (any more)
        or the account is disabled. Every outcome is audited, failures included."""
        if not _TOKEN_RE.fullmatch(token):
            raise SightGuardError(ErrorCode.UNAUTHENTICATED, INVALID_LINK)
        session_id, secret = new_ulid(), secrets.token_urlsafe(32)
        expires = _now() + timedelta(days=self._web.session_days)
        ip = audit_ip(client_ip)
        error: SightGuardError | None = None
        created = False
        with self._db.transaction() as conn:  # the audit row commits even when sign-in fails
            audit = AuditRepository(conn)
            email = LoginTokenRepository(conn).consume(_sha256(token))
            user: UserRecord | None = None
            if email is None:
                error = SightGuardError(ErrorCode.UNAUTHENTICATED, INVALID_LINK)
            else:
                try:
                    user, created = self._user_for_sign_in(conn, email)
                except SightGuardError as refused:
                    error = refused
            if user is not None and user.disabled_at is not None:
                error = SightGuardError(ErrorCode.PERMISSION_DENIED, "this account is disabled")
            owner = user.owner_id if user is not None else None
            if error is not None:
                audit.insert(
                    AuditEvent("auth.login", error.code, transport, owner_id=owner, client_ip=ip)
                )
            elif user is not None:
                SessionRepository(conn).insert(session_id, user.id, _sha256(secret), expires)
                audit.insert(
                    AuditEvent(
                        "auth.signup" if created else "auth.login",
                        "ok",
                        transport,
                        key_id=f"{SESSION_KEY_PREFIX}{session_id}",
                        owner_id=owner,
                        client_ip=ip,
                    )
                )
        if error is not None or user is None:
            raise error or SightGuardError(ErrorCode.UNAUTHENTICATED, INVALID_LINK)
        log_event("signed_in", logging.INFO, new_account=created)
        session = WebSession(session_id, user, expires)
        return IssuedSession(session, f"{session_id}.{secret}", created)

    # --- sessions ------------------------------------------------------------------------------

    def authenticate(self, cookie_value: str) -> WebSession:
        """The live session for a cookie value, or ``UNAUTHENTICATED``."""
        denied = SightGuardError(ErrorCode.UNAUTHENTICATED, "not signed in")
        session_id, _, secret = cookie_value.partition(".")
        if not is_ulid(session_id) or not _TOKEN_RE.fullmatch(secret):
            raise denied
        with self._db.transaction() as conn:
            record = SessionRepository(conn).find(session_id)
        expected = record.secret_hash if record else _DECOY_DIGEST
        valid = hmac.compare_digest(_sha256(secret), expected)
        if record is None or not valid or record.expires_at <= _now():
            raise denied
        if record.user.disabled_at is not None:
            raise SightGuardError(ErrorCode.PERMISSION_DENIED, "this account is disabled")
        return WebSession(record.id, record.user, record.expires_at)

    def csrf_token(self, session: WebSession) -> str:
        return hmac.new(self._pepper, f"csrf.{session.id}".encode(), hashlib.sha256).hexdigest()

    def check_csrf(self, session: WebSession, presented: str | None) -> None:
        if presented is None or not hmac.compare_digest(self.csrf_token(session), presented):
            raise SightGuardError(ErrorCode.PERMISSION_DENIED, "missing or invalid CSRF token")

    def logout(self, session: WebSession, transport: str, client_ip: str | None) -> None:
        with self._db.transaction() as conn:
            SessionRepository(conn).delete(session.id)
            AuditRepository(conn).insert(self._event(session, "auth.logout", transport, client_ip))

    def logout_everywhere(self, session: WebSession, transport: str, client_ip: str | None) -> int:
        with self._db.transaction() as conn:
            ended = SessionRepository(conn).delete_for_user(session.user.id)
            AuditRepository(conn).insert(
                self._event(session, "auth.logout_all", transport, client_ip)
            )
        return ended

    def delete_account(
        self,
        session: WebSession,
        confirm_email: str,
        blobs: AssetBlobs,
        transport: str,
        client_ip: str | None,
    ) -> int:
        """Erase the account and everything it owns; return how many images were erased.

        ``confirm_email`` must be the account's own address (a deliberate act, not one click).
        Blob files are removed inside the transaction: if one cannot be, every row is kept and
        the user can retry (files already removed stay removed). 409 ``conflict`` while an agent
        run is active. The audit log keeps its rows (opaque IDs only) plus one for this deletion."""
        if confirm_email.strip().lower() != session.user.email:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "type your account's email to confirm")
        with self._db.transaction() as conn:
            erased = UserRepository(conn).delete_account(session.user.id)
            if erased is None:
                raise SightGuardError(
                    ErrorCode.CONFLICT, "an agent run is active: wait for it to finish first"
                )
            for asset_id in erased:
                blobs.delete_all(asset_id)
            AuditRepository(conn).insert(
                self._event(session, "account.delete", transport, client_ip)
            )
        log_event("account_deleted", logging.INFO, assets=len(erased))
        return len(erased)

    # --- API keys ------------------------------------------------------------------------------

    def list_keys(self, session: WebSession) -> list[KeyInfo]:
        with self._db.transaction() as conn:
            return UserKeyRepository(conn).for_owner(session.user.owner_id)

    def create_key(  # noqa: PLR0913, PLR0917  (each argument is a distinct, validated input)
        self,
        session: WebSession,
        name: str,
        scopes: frozenset[Scope],
        expires_in_days: int | None,
        transport: str,
        client_ip: str | None,
    ) -> CreatedKey:
        """A new key for the user's own owner. Scopes must be a non-empty subset of the
        session's own; the plaintext key is returned once and only its HMAC is stored."""
        if not _KEY_NAME_RE.fullmatch(name):
            raise SightGuardError(
                ErrorCode.INVALID_REQUEST, "key name: 1-40 letters, digits, spaces, _ . -"
            )
        if not scopes or not scopes <= WEB_SCOPES:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "choose at least one valid scope")
        expires = _now() + timedelta(days=expires_in_days) if expires_in_days else None
        owner = session.user.owner_id
        key, record = generate_key(self._pepper_text, scopes, expires, owner)
        with self._db.transaction() as conn:
            repo = UserKeyRepository(conn)
            repo.lock_owner(owner)
            if repo.count_active(owner) >= self._web.max_keys_per_user:
                raise SightGuardError(
                    ErrorCode.QUOTA_EXCEEDED,
                    f"at most {self._web.max_keys_per_user} active keys: revoke one first",
                )
            repo.insert(record, name)
            AuditRepository(conn).insert(self._event(session, "key.create", transport, client_ip))
            info = next(k for k in repo.for_owner(owner) if k.id == record.id)
        return CreatedKey(key, info)

    def revoke_key(
        self, session: WebSession, key_id: str, transport: str, client_ip: str | None
    ) -> None:
        with self._db.transaction() as conn:
            revoked = UserKeyRepository(conn).revoke(session.user.owner_id, key_id)
            outcome = "ok" if revoked else "not_found"
            AuditRepository(conn).insert(
                self._event(session, "key.revoke", transport, client_ip, outcome)
            )
        if not revoked:
            raise SightGuardError(ErrorCode.NOT_FOUND, "no such active key")

    @staticmethod
    def _event(
        session: WebSession,
        action: str,
        transport: str,
        client_ip: str | None,
        outcome: str = "ok",
    ) -> AuditEvent:
        return AuditEvent(
            action,
            outcome,
            transport,
            key_id=f"{SESSION_KEY_PREFIX}{session.id}",
            owner_id=session.user.owner_id,
            client_ip=audit_ip(client_ip),
        )
