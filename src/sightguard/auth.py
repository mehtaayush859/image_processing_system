"""API-key authentication and scope checks (SR-10, SR-11).

Key format: ``sg_<12 hex id>_<43 char secret>``. The secret has 256 bits of entropy and is never
stored: the server keeps only HMAC-SHA256(pepper, id + secret), where the pepper is an env-only
secret. A leaked key list is therefore useless without the pepper. Comparison is constant-time,
and unknown ids still compute an HMAC so timing does not reveal which ids exist.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from sightguard.errors import ErrorCode, SightGuardError

MIN_PEPPER_LENGTH = 32
_KEY_RE = re.compile(r"sg_([0-9a-f]{12})_([A-Za-z0-9_-]{43})")


class Scope(StrEnum):
    TRANSFORM = "transform"


class ApiKeyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[0-9a-f]{12}$")
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    scopes: frozenset[Scope]
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Principal:
    key_id: str
    scopes: frozenset[Scope]

    def require(self, scope: Scope) -> None:
        if scope not in self.scopes:
            raise SightGuardError(ErrorCode.PERMISSION_DENIED, f"key lacks the '{scope}' scope")


def _digest(pepper: bytes, key_id: str, secret: str) -> str:
    return hmac.new(pepper, f"{key_id}.{secret}".encode(), hashlib.sha256).hexdigest()


def generate_key(
    pepper: str, scopes: Iterable[Scope], expires_at: datetime | None = None
) -> tuple[str, ApiKeyRecord]:
    """Return (key to hand to the client once, record to store on the server)."""
    key_id = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    record = ApiKeyRecord(
        id=key_id,
        hash=_digest(pepper.encode(), key_id, secret),
        scopes=frozenset(scopes),
        expires_at=expires_at,
    )
    return f"sg_{key_id}_{secret}", record


class KeyStore:
    def __init__(self, pepper: str, records: Iterable[ApiKeyRecord]) -> None:
        if len(pepper) < MIN_PEPPER_LENGTH:
            raise ValueError(f"API key pepper must be at least {MIN_PEPPER_LENGTH} characters")
        self._pepper = pepper.encode()
        self._records = {r.id: r for r in records}
        self._decoy = "0" * 64

    def authenticate(self, authorization: str | None) -> Principal:
        denied = SightGuardError(ErrorCode.UNAUTHENTICATED, "missing or invalid API key")
        scheme, _, token = (authorization or "").partition(" ")
        match = _KEY_RE.fullmatch(token) if scheme.lower() == "bearer" else None
        if match is None:
            raise denied
        key_id, secret = match.groups()
        record = self._records.get(key_id)
        expected = record.hash if record else self._decoy
        valid = hmac.compare_digest(_digest(self._pepper, key_id, secret), expected)
        if record is None or not valid:
            raise denied
        if record.expires_at is not None and record.expires_at <= datetime.now(UTC):
            raise denied
        return Principal(record.id, record.scopes)
