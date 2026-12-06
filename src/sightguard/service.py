"""Transport-agnostic application service shared by REST and gRPC (one behaviour, two APIs)."""

from __future__ import annotations

import logging
import time

from sightguard.auth import KeyStore, Principal, Scope
from sightguard.config import Settings
from sightguard.errors import SightGuardError
from sightguard.imaging import TransformResult, TransformSpec
from sightguard.logs import log_event
from sightguard.sandbox import Sandbox


class ImageService:
    def __init__(self, settings: Settings, sandbox: Sandbox | None = None) -> None:
        self.limits = settings.limits
        self.keys: KeyStore = settings.key_store()
        self.sandbox = sandbox or Sandbox(settings.limits)

    def authorize(self, authorization: str | None, scope: Scope, transport: str) -> Principal:
        """Authenticate and check one scope. Failures are logged without any header content."""
        try:
            principal = self.keys.authenticate(authorization)
            principal.require(scope)
        except SightGuardError as err:
            log_event("auth_denied", logging.WARNING, transport=transport, code=err.code)
            raise
        return principal

    def transform(
        self, principal: Principal, data: bytes, spec: TransformSpec, transport: str
    ) -> TransformResult:
        principal.require(Scope.TRANSFORM)
        started = time.perf_counter()
        code = "ok"
        try:
            return self.sandbox.run(data, spec)
        except SightGuardError as err:
            code = err.code
            raise
        finally:
            log_event(
                "transform",
                transport=transport,
                key_id=principal.key_id,
                ops=",".join(type(op).__name__.lower() for op in spec.ops),
                bytes_in=len(data),
                code=code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
