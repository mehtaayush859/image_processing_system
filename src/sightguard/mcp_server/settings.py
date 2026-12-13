"""MCP server configuration: ``SIGHTGUARD_URL``, ``SIGHTGUARD_API_KEY``, ``SIGHTGUARD_MCP__*``."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.client import DEFAULT_URL
from sightguard.netutil import is_loopback
from sightguard.telemetry.settings import TelemetrySettings


class McpSettings(BaseModel):
    """The HTTP transport. It serves plain HTTP, so it may only listen on loopback; a remote
    deployment needs a TLS-terminating proxy and OAuth, which M7 does not ship (ADR-0016)."""

    model_config = {"frozen": True}

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65_535)
    # SHA-256 (hex) of the bearer token clients must send. Only the hash lives in the server's
    # environment, so reading it there does not let anyone call the server.
    token_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, host: str) -> str:
        if not is_loopback(host):
            raise ValueError("mcp.host must be a loopback address (127.0.0.1, ::1, localhost)")
        return host


class McpServerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    # The server is a REST client with its own key (never the MCP client's token): least
    # privilege lives in that key's scopes, e.g. search + assets:read only.
    url: str = DEFAULT_URL
    api_key: SecretStr | None = Field(default=None, min_length=1)
    ca_cert: Path | None = None
    mcp: McpSettings = Field(default_factory=McpSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
