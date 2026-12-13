"""Domain errors with stable, client-facing codes.

Messages are written by us, never copied from library exceptions (audit S8), so they are safe to
return to callers. Each transport maps the code to its own status (HTTP status, gRPC code).
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    UNAUTHENTICATED = "unauthenticated"
    PERMISSION_DENIED = "permission_denied"
    NOT_FOUND = "not_found"
    NOT_READY = "not_ready"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXCEEDED = "quota_exceeded"
    CONFLICT = "conflict"  # the resource is in another state (e.g. an approval already used)
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNSUPPORTED_FORMAT = "unsupported_format"
    CORRUPT_IMAGE = "corrupt_image"
    LIMIT_EXCEEDED = "limit_exceeded"
    RESOURCE_EXHAUSTED = "resource_exhausted"
    BUSY = "busy"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class SightGuardError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __reduce__(self) -> tuple[type[SightGuardError], tuple[ErrorCode, str]]:
        return (type(self), (self.code, self.message))


class RateLimitedError(SightGuardError):
    """Too many requests; ``retry_after`` is whole seconds until one more request is allowed."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(ErrorCode.RATE_LIMITED, "rate limit exceeded; retry later")
        self.retry_after = retry_after

    def __reduce__(self) -> tuple[type[RateLimitedError], tuple[int]]:  # type: ignore[override]
        return (type(self), (self.retry_after,))
