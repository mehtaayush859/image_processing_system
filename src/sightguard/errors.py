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
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNSUPPORTED_FORMAT = "unsupported_format"
    CORRUPT_IMAGE = "corrupt_image"
    LIMIT_EXCEEDED = "limit_exceeded"
    RESOURCE_EXHAUSTED = "resource_exhausted"
    BUSY = "busy"
    INTERNAL = "internal"


class SightGuardError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __reduce__(self) -> tuple[type[SightGuardError], tuple[ErrorCode, str]]:
        return (type(self), (self.code, self.message))
