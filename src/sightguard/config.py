"""Configuration from environment variables only (prefix ``SIGHTGUARD_``); no secrets in files.

Two modes, chosen by ``SIGHTGUARD_DATABASE_URL``:

* **stateless** (unset): keys come from ``SIGHTGUARD_API_KEYS``; only ``transform`` is served.
* **storage** (set): keys, owners, assets and audit events live in Postgres, image bytes under
  ``SIGHTGUARD_BLOB_DIR``. Env keys are refused, so there is exactly one source of truth.

The ingest worker (``sightguard-worker``) reads ``WorkerSettings``: the same variable names, but
its own process, so ``SIGHTGUARD_DATABASE_URL`` there is the worker role's URL.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from pydantic import (
    BaseModel,
    Field,
    FilePath,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    SecretStr,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.accounts.settings import MailSettings, WebSettings
from sightguard.agent.settings import AgentWebSettings
from sightguard.auth import MIN_PEPPER_LENGTH, ApiKeyRecord, Scope
from sightguard.imaging import Limits
from sightguard.llm.settings import LlmSettings
from sightguard.netutil import is_loopback
from sightguard.rag.settings import RagSettings
from sightguard.ratelimit import RateLimits
from sightguard.scan.settings import ScanSettings
from sightguard.search.settings import SearchSettings
from sightguard.storage.access import MIN_AUDIT_RETENTION_DAYS
from sightguard.telemetry.settings import TelemetrySettings


def _host_of(bind: str) -> str:
    return bind.rsplit(":", 1)[0].strip("[]")


class IngestSettings(BaseModel):
    """Worker queue behaviour (``SIGHTGUARD_INGEST__*``)."""

    model_config = {"frozen": True}

    poll_seconds: PositiveFloat = 1.0  # idle wait between empty claims
    lease_seconds: PositiveInt = 120  # a crashed worker's job is retried after this
    max_attempts: PositiveInt = 3  # N5; counted at claim, so crashes count too
    retry_base_seconds: NonNegativeFloat = 5.0  # backoff: base * 2^(attempt - 1)
    # How often retention runs (expired sign-in tokens and sessions, old access requests and
    # audit events); 0 turns it off.
    purge_interval_seconds: NonNegativeFloat = 3600.0
    # Access requests (invite mode) not repeated for this many days are deleted.
    access_request_days: PositiveInt = 30
    # Audit events older than this are deleted; 0 keeps them forever. At least 30 (also
    # enforced by the database), so recent evidence always survives.
    audit_retention_days: NonNegativeInt = 365

    @model_validator(mode="after")
    def _audit_floor(self) -> Self:
        days = self.audit_retention_days
        if 0 < days < MIN_AUDIT_RETENTION_DAYS:
            raise ValueError(
                f"ingest.audit_retention_days must be 0 (keep) or at least "
                f"{MIN_AUDIT_RETENTION_DAYS}"
            )
        return self


# The worker's sandbox loads OCR (and optionally classifier) runtimes, whose libraries and thread
# stacks reserve far more address space than they use. Measured in the Linux image (2026-12-07):
# rules-only VmPeak ~1.6 GB / RSS ~0.35 GB; with the classifier VmPeak ~2.7 GB / RSS ~1.35 GB.
# RLIMIT_AS caps address space, so the worker needs a larger cap than the transform API.
WORKER_MEMORY_BYTES = 4 * 1024**3

# RLIMIT_CPU counts CPU time across all of a child's threads, and the worker's ONNX Runtime
# sessions run several. A scan of an ordinary image cost ~20-26 CPU-s on a 4-core GitHub runner
# (AMD EPYC 7763, 2026-12-14), so a 20 s budget killed it before the 30 s wall clock (F5). The
# worker's budget is the wall budget times its threads: the wall clock stays the real bound.
WORKER_CPU_SECONDS = 60


@dataclass(frozen=True, slots=True)
class WorkerLimits(Limits):
    """``Limits`` with the worker's memory and CPU defaults, kept when other fields change."""

    memory_bytes: int = WORKER_MEMORY_BYTES
    cpu_seconds: int = WORKER_CPU_SECONDS


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    database_url: SecretStr  # the sightguard_worker role
    blob_dir: Path
    db_pool_size: PositiveInt = 2
    limits: WorkerLimits = Field(default_factory=WorkerLimits)
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    scan: ScanSettings = Field(default_factory=ScanSettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)

    @model_validator(mode="after")
    def _lease_outlives_a_job(self) -> Self:
        """A lease shorter than one sandbox run would hand live jobs to a second worker."""
        if self.ingest.lease_seconds <= self.limits.wall_seconds + self.limits.queue_seconds:
            raise ValueError("ingest.lease_seconds must exceed limits.wall_seconds + queue_seconds")
        return self

    @model_validator(mode="after")
    def _cpu_budget_covers_the_threads(self) -> Self:
        """A smaller CPU budget kills multi-threaded scans before the wall clock (F5)."""
        threads = max(self.scan.ocr_threads, self.search.threads)
        if self.limits.cpu_seconds < self.limits.wall_seconds * threads:
            raise ValueError(
                "limits.cpu_seconds must be at least limits.wall_seconds times the worker's "
                f"threads (max of scan.ocr_threads, search.threads = {threads})"
            )
        return self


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
    # Reverse proxies (IPs or CIDRs) allowed to name the client in X-Forwarded-For. Empty: the
    # client is the TCP peer. Behind a proxy, list exactly the proxy's address, or every user
    # shares its IP (one rate-limit bucket, useless audit IPs).
    trusted_proxies: list[str] = Field(default_factory=list, max_length=16)
    # Serve /docs (Swagger UI, which loads scripts from a CDN and so gets no CSP) and
    # /openapi.json. Off by default: production exposes no schema; turn it on for development.
    api_docs: bool = False
    limits: Limits = Field(default_factory=Limits)
    rate_limits: RateLimits = Field(default_factory=RateLimits)
    # Storage mode. The URL is for the least-privilege app role (see storage/migrations).
    database_url: SecretStr | None = None
    db_pool_size: PositiveInt = 10
    blob_dir: Path | None = None
    max_assets_per_owner: PositiveInt = 1000
    search: SearchSettings = Field(default_factory=SearchSettings)
    llm: LlmSettings = Field(default_factory=LlmSettings)
    rag: RagSettings = Field(default_factory=RagSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
    web: WebSettings = Field(default_factory=WebSettings)  # M10 accounts and the web app
    mail: MailSettings = Field(default_factory=MailSettings)
    agent: AgentWebSettings = Field(default_factory=AgentWebSettings)  # M12 web agent

    @property
    def tls(self) -> tuple[Path, Path] | None:
        if self.tls_cert_file and self.tls_key_file:
            return self.tls_cert_file, self.tls_key_file
        return None

    @model_validator(mode="after")
    def _one_key_source(self) -> Self:
        """Env keys are stateless: no owner, so no asset scopes, and never mixed with DB keys."""
        if (self.database_url is None) != (self.blob_dir is None):
            raise ValueError("set both database_url and blob_dir, or neither")
        if self.database_url is not None and self.api_keys:
            raise ValueError("api_keys must be empty when database_url is set (keys are in the DB)")
        if any(r.scopes - {Scope.TRANSFORM} or r.owner_id for r in self.api_keys):
            raise ValueError("env api_keys may only hold the 'transform' scope and no owner")
        return self

    @model_validator(mode="after")
    def _proxies_are_networks(self) -> Self:
        """Each entry must parse as an IP or network; trusting every address would let any
        client forge its IP, so a catch-all network is refused."""
        for entry in self.trusted_proxies:
            try:
                network = ipaddress.ip_network(entry.strip(), strict=False)
            except ValueError:
                raise ValueError(f"trusted_proxies: not an IP or CIDR: {entry!r}") from None
            if network.prefixlen == 0:
                raise ValueError("trusted_proxies must not trust every address")
        return self

    @model_validator(mode="after")
    def _require_tls_off_loopback(self) -> Self:
        """SR-14 / audit S4-S5: plaintext is only allowed on loopback interfaces."""
        if (self.tls_cert_file is None) != (self.tls_key_file is None):
            raise ValueError("set both tls_cert_file and tls_key_file, or neither")
        public = [h for h in (_host_of(self.grpc_bind), self.rest_host) if not is_loopback(h)]
        if public and self.tls is None and not self.allow_insecure_bind:
            raise ValueError(f"binding to {public} requires TLS (set tls_cert_file/tls_key_file)")
        return self
