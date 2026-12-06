"""Configuration from environment variables only (prefix ``SIGHTGUARD_``); no secrets in files."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Self

from pydantic import Field, FilePath, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.auth import MIN_PEPPER_LENGTH, ApiKeyRecord, KeyStore
from sightguard.imaging import Limits


def _host_of(bind: str) -> str:
    return bind.rsplit(":", 1)[0].strip("[]")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    api_key_pepper: SecretStr = Field(min_length=MIN_PEPPER_LENGTH)
    api_keys: list[ApiKeyRecord] = Field(default_factory=list)
    grpc_bind: str = "127.0.0.1:50052"
    rest_host: str = "127.0.0.1"
    rest_port: int = 8000
    tls_cert_file: FilePath | None = None
    tls_key_file: FilePath | None = None
    # Escape hatch for TLS terminated elsewhere (e.g. a service mesh). Off by default.
    allow_insecure_bind: bool = False
    limits: Limits = Field(default_factory=Limits)

    @property
    def tls(self) -> tuple[Path, Path] | None:
        if self.tls_cert_file and self.tls_key_file:
            return self.tls_cert_file, self.tls_key_file
        return None

    def key_store(self) -> KeyStore:
        return KeyStore(self.api_key_pepper.get_secret_value(), self.api_keys)

    @model_validator(mode="after")
    def _require_tls_off_loopback(self) -> Self:
        """SR-14 / audit S4-S5: plaintext is only allowed on loopback interfaces."""
        if (self.tls_cert_file is None) != (self.tls_key_file is None):
            raise ValueError("set both tls_cert_file and tls_key_file, or neither")
        public = [h for h in (_host_of(self.grpc_bind), self.rest_host) if not is_loopback(h)]
        if public and self.tls is None and not self.allow_insecure_bind:
            raise ValueError(f"binding to {public} requires TLS (set tls_cert_file/tls_key_file)")
        return self
