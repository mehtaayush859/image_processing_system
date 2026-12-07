"""API keys: 256-bit secrets, stored only as peppered HMAC, compared in constant time (SR-10)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sightguard.auth import ApiKeyRecord, KeyStore, Scope, generate_key
from sightguard.errors import ErrorCode, SightGuardError

PEPPER = "p" * 32


def store_with(*records: ApiKeyRecord) -> KeyStore:
    return KeyStore.from_records(PEPPER, records)


def auth_code(store: KeyStore, header: str | None) -> ErrorCode:
    with pytest.raises(SightGuardError) as exc:
        store.authenticate(header)
    return exc.value.code


def test_generated_key_authenticates_with_its_scopes() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    principal = store_with(record).authenticate(f"Bearer {key}")
    assert principal.key_id == record.id
    assert principal.scopes == frozenset({Scope.TRANSFORM})


def test_secret_has_256_bits_and_is_not_stored() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    secret = key[16:]  # "sg_" + 12-char id + "_"
    assert len(secret) >= 43  # 32 bytes, urlsafe base64
    assert secret not in record.model_dump_json()


def test_hash_depends_on_pepper() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    assert (
        auth_code(KeyStore.from_records("q" * 32, [record]), f"Bearer {key}")
        is ErrorCode.UNAUTHENTICATED
    )


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Bearer",
        "Basic dXNlcjpwYXNz",
        "Bearer sg_deadbeef0000_" + "A" * 43,  # unknown key id
        "Bearer not-a-key",
        "Bearer sg_\n\x1b[31m_injected",
    ],
)
def test_bad_credentials(header: str | None) -> None:
    _, record = generate_key(PEPPER, {Scope.TRANSFORM})
    assert auth_code(store_with(record), header) is ErrorCode.UNAUTHENTICATED


def test_wrong_secret_for_known_id() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    forged = key[:-4] + ("AAAA" if not key.endswith("AAAA") else "BBBB")
    assert auth_code(store_with(record), f"Bearer {forged}") is ErrorCode.UNAUTHENTICATED


def test_expired_key() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    expired = record.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    assert auth_code(store_with(expired), f"Bearer {key}") is ErrorCode.UNAUTHENTICATED


def test_scope_check_is_deny_by_default() -> None:
    key, record = generate_key(PEPPER, set())
    principal = store_with(record).authenticate(f"Bearer {key}")
    with pytest.raises(SightGuardError) as exc:
        principal.require(Scope.TRANSFORM)
    assert exc.value.code is ErrorCode.PERMISSION_DENIED


def test_short_pepper_is_rejected() -> None:
    with pytest.raises(ValueError, match="pepper"):
        KeyStore.from_records("short", [])


def test_revoked_key() -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    revoked = record.model_copy(update={"revoked_at": datetime.now(UTC)})
    assert auth_code(store_with(revoked), f"Bearer {key}") is ErrorCode.UNAUTHENTICATED


def test_principal_carries_owner() -> None:
    owner = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    key, record = generate_key(PEPPER, {Scope.ASSETS_READ}, owner_id=owner)
    principal = store_with(record).authenticate(f"Bearer {key}")
    assert principal.require_owner(Scope.ASSETS_READ) == owner


def test_require_owner_needs_scope_and_owner() -> None:
    key, record = generate_key(PEPPER, {Scope.ASSETS_READ})  # stateless key: no owner
    principal = store_with(record).authenticate(f"Bearer {key}")
    with pytest.raises(SightGuardError) as exc:
        principal.require_owner(Scope.ASSETS_READ)
    assert exc.value.code is ErrorCode.PERMISSION_DENIED
    with pytest.raises(SightGuardError) as exc:
        principal.require_owner(Scope.ASSETS_WRITE)
    assert exc.value.code is ErrorCode.PERMISSION_DENIED


def test_owner_id_must_be_a_ulid() -> None:
    with pytest.raises(ValueError, match="owner_id"):
        generate_key(PEPPER, set(), owner_id="../other")
