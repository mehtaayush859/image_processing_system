"""Prometheus metrics (the default registry, so process and GC metrics come for free).

Every label takes values from a bounded set: route templates, known gRPC methods, error codes and
outcomes. Never a key, owner or asset ID: unbounded labels would let callers grow the server's
memory without limit, and identifiers do not belong on an unauthenticated endpoint.
"""

from __future__ import annotations

from typing import Final

from prometheus_client import Counter, Histogram, start_http_server

from sightguard.telemetry.settings import TelemetrySettings

# Image work and LLM calls take seconds, not milliseconds; default buckets stop at 10 s.
SLOW_BUCKETS: Final = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0, 120.0)

REQUESTS: Final = Counter(
    "sightguard_requests", "API requests handled.", ["transport", "route", "code"]
)
REQUEST_SECONDS: Final = Histogram(
    "sightguard_request_duration_seconds",
    "API request latency.",
    ["transport", "route"],
    buckets=SLOW_BUCKETS,
)
AUTH_DENIED: Final = Counter(
    "sightguard_auth_denied", "Requests refused by authentication or scope.", ["transport", "code"]
)
RATE_LIMITED: Final = Counter(
    "sightguard_rate_limited", "Requests refused by a rate limit.", ["transport", "limit"]
)
SANDBOX_RUNS: Final = Counter(
    "sightguard_sandbox_runs",
    "Sandbox child runs by outcome (resource_exhausted: killed by a limit).",
    ["outcome"],
)
SANDBOX_SECONDS: Final = Histogram(
    "sightguard_sandbox_duration_seconds",
    "Sandbox run time, queueing included.",
    buckets=SLOW_BUCKETS,
)
INGEST_JOBS: Final = Counter(
    "sightguard_ingest_jobs",
    "Ingest jobs by outcome (ok, quarantined, a rejection reason, retry:<code>, lost).",
    ["outcome"],
)
INGEST_SECONDS: Final = Histogram(
    "sightguard_ingest_duration_seconds", "Ingest job time.", buckets=SLOW_BUCKETS
)
LLM_REQUESTS: Final = Counter(
    "sightguard_llm_requests", "Language-model calls by outcome.", ["provider", "outcome"]
)
LLM_TOKENS: Final = Counter(
    "sightguard_llm_tokens", "Tokens reported by the model.", ["provider", "kind"]
)
LLM_SECONDS: Final = Histogram(
    "sightguard_llm_duration_seconds",
    "Language-model call time.",
    ["provider"],
    buckets=SLOW_BUCKETS,
)


def serve_metrics(settings: TelemetrySettings) -> bool:
    """Serve /metrics on its own port in a daemon thread if configured. True if started."""
    if settings.metrics_port is None:
        return False
    start_http_server(settings.metrics_port, addr=settings.metrics_host)
    return True
