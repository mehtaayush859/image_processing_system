"""API-key authentication and scope checks (SR-10, SR-11).

Key format: ``sg_<12 hex id>_<43 char secret>``. The secret has 256 bits of entropy and is never
stored: the server keeps only HMAC-SHA256(pepper, id + secret), where the pepper is an env-only
secret. A leaked key list is therefore useless without the pepper. Comparison is constant-time,
and unknown ids still compute an HMAC so timing does not reveal which ids exist.

Records come from a lookup function: the env list in stateless mode, or Postgres (M2), where a
key belongs to an owner (tenant) and can be revoked. Expiry and revocation are checked here, so
both sources share one decision.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import ULID_PATTERN

MIN_PEPPER_LENGTH = 32
_KEY_RE = re.compile(r"sg_([0-9a-f]{12})_([A-Za-z0-9_-]{43})")


class Scope(StrEnum):
    TRANSFORM = "transform"
    ASSETS_READ = "assets:read"
    ASSETS_WRITE = "assets:write"
    SEARCH = "search"
    ASK = "ask"  # M6 RAG: LLM answers quoting the caller's image text


class ApiKeyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    scopes: frozenset[Scope]
    owner_id: str | None = Field(default=None, pattern=f"^{ULID_PATTERN}$")
    expires_at: datetime | None = None
    revoked_at: datetime | None = None


type KeyLookup = Callable[[str], ApiKeyRecord | None]


@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated caller. ``owner_id`` is None only for stateless (env) keys."""

    key_id: str
    scopes: frozenset[Scope]
    owner_id: str | None = None

    def require(self, scope: Scope) -> None:
        if scope not in self.scopes:
            raise SightGuardError(ErrorCode.PERMISSION_DENIED, f"key lacks the '{scope}' scope")

    def require_owner(self, scope: Scope) -> str:
        """Check ``scope`` and return the owner that every data access is filtered by (SR-13)."""
        self.require(scope)
        if self.owner_id is None:
            raise SightGuardError(ErrorCode.PERMISSION_DENIED, "key is not bound to an owner")
        return self.owner_id


def _digest(pepper: bytes, key_id: str, secret: str) -> str:
    return hmac.new(pepper, f"{key_id}.{secret}".encode(), hashlib.sha256).hexdigest()


def generate_key(
    pepper: str,
    scopes: Iterable[Scope],
    expires_at: datetime | None = None,
    owner_id: str | None = None,
) -> tuple[str, ApiKeyRecord]:
    """Return (key to hand to the client once, record to store on the server)."""
    key_id = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    record = ApiKeyRecord(
        id=key_id,
        hash=_digest(pepper.encode(), key_id, secret),
        scopes=frozenset(scopes),
        owner_id=owner_id,
        expires_at=expires_at,
    )
    return f"sg_{key_id}_{secret}", record


class KeyStore:
    def __init__(self, pepper: str, lookup: KeyLookup) -> None:
        if len(pepper) < MIN_PEPPER_LENGTH:
            raise ValueError(f"API key pepper must be at least {MIN_PEPPER_LENGTH} characters")
        self._pepper = pepper.encode()
        self._lookup = lookup
        self._decoy = "0" * 64

    @classmethod
    def from_records(cls, pepper: str, records: Iterable[ApiKeyRecord]) -> KeyStore:
        """A store over a fixed list (stateless mode, tests)."""
        return cls(pepper, {r.id: r for r in records}.get)

    def authenticate(self, authorization: str | None) -> Principal:
        denied = SightGuardError(ErrorCode.UNAUTHENTICATED, "missing or invalid API key")
        scheme, _, token = (authorization or "").partition(" ")
        match = _KEY_RE.fullmatch(token) if scheme.lower() == "bearer" else None
        if match is None:
            raise denied
        key_id, secret = match.groups()
        record = self._lookup(key_id)
        expected = record.hash if record else self._decoy
        valid = hmac.compare_digest(_digest(self._pepper, key_id, secret), expected)
        if record is None or not valid or record.revoked_at is not None:
            raise denied
        if record.expires_at is not None and record.expires_at <= datetime.now(UTC):
            raise denied
        return Principal(record.id, record.scopes, record.owner_id)
