"""Configuration comes from the environment and refuses unsafe combinations."""

from __future__ import annotations

from pathlib import Path

import pytest

from sightguard.auth import Scope, generate_key
from sightguard.config import Settings, is_loopback

PEPPER = "e" * 40


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("SIGHTGUARD_API_KEY_PEPPER", PEPPER)
    return monkeypatch


def test_loads_keys_and_nested_limits_from_env(env: pytest.MonkeyPatch) -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    env.setenv("SIGHTGUARD_API_KEYS", f"[{record.model_dump_json()}]")
    env.setenv("SIGHTGUARD_LIMITS__MAX_OPS", "3")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.limits.max_ops == 3
    assert settings.key_store().authenticate(f"Bearer {key}").key_id == record.id


def test_pepper_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SIGHTGUARD_API_KEY_PEPPER", raising=False)
    with pytest.raises(ValueError, match="api_key_pepper"):
        Settings()  # type: ignore[call-arg]


def test_pepper_is_not_printed(env: pytest.MonkeyPatch) -> None:
    settings = Settings()  # type: ignore[call-arg]
    assert PEPPER not in repr(settings)
    assert PEPPER not in str(settings.model_dump())


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("myhost", False),
    ],
)
def test_is_loopback(host: str, expected: bool) -> None:
    assert is_loopback(host) is expected


def test_public_rest_bind_needs_tls(env: pytest.MonkeyPatch) -> None:
    env.setenv("SIGHTGUARD_REST_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="TLS"):
        Settings()  # type: ignore[call-arg]
    env.setenv("SIGHTGUARD_ALLOW_INSECURE_BIND", "true")
    assert Settings().allow_insecure_bind  # type: ignore[call-arg]


def test_tls_files_come_in_pairs(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cert = tmp_path / "cert.pem"
    cert.write_text("x")
    env.setenv("SIGHTGUARD_TLS_CERT_FILE", str(cert))
    with pytest.raises(ValueError, match="both"):
        Settings()  # type: ignore[call-arg]
