"""Telemetry configuration (``SIGHTGUARD_TELEMETRY__*``), shared by every process.

Both exports are off by default, so tests, CI and a plain ``uv run`` stay offline. Request IDs and
the JSON log fields do not depend on these settings.
"""

from __future__ import annotations

from typing import Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from sightguard.netutil import is_loopback


class TelemetrySettings(BaseModel):
    model_config = {"frozen": True}

    # OTLP/gRPC collector, e.g. http://127.0.0.1:4317 (Jaeger). None: spans are not exported.
    otlp_endpoint: str | None = None
    export_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # Share of new traces kept. A trusted parent's sampling decision is followed instead.
    sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    # False: a client's traceparent is only linked, never the parent (no forced sampling, no
    # splicing spans into other traces). True only behind a trusted proxy or in development.
    trust_incoming_context: bool = False
    # Prometheus /metrics. None: not served. It has no authentication, hence loopback by default.
    metrics_host: str = "127.0.0.1"
    metrics_port: int | None = Field(default=None, ge=1, le=65_535)

    @model_validator(mode="after")
    def _endpoint_is_safe(self) -> Self:
        """Spans carry IDs and timings of real users: off this host they must travel over TLS."""
        if self.otlp_endpoint is None:
            return self
        parts = urlsplit(self.otlp_endpoint)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("telemetry.otlp_endpoint must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("telemetry.otlp_endpoint must not carry credentials or a query")
        if parts.scheme == "http" and not is_loopback(parts.hostname):
            raise ValueError("telemetry.otlp_endpoint must use https unless the host is loopback")
        return self
