"""The request ID of the work in progress (N10), held in a ``ContextVar``.

A ``ContextVar`` follows the code that runs for one request: across ``await`` in the REST app,
into Starlette's thread pool (which copies the context) and through the gRPC handler thread. The
log formatter and the audit log read it, so every log line and audit row of a request carries the
same ID without passing it through every function.

IDs are always generated here (ULIDs), never taken from a client header: a client-chosen ID could
impersonate another request in the logs. The worker re-enters the ID stored with an upload's job,
so the upload and its processing share one ID.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sightguard.ids import is_ulid, new_ulid

_REQUEST_ID: ContextVar[str | None] = ContextVar("sightguard_request_id", default=None)


def current_request_id() -> str | None:
    """The ID of the request being handled, or None outside one."""
    return _REQUEST_ID.get()


@contextmanager
def request_scope(request_id: str | None = None) -> Iterator[str]:
    """Run the block as one request: ``request_id`` if given (a stored ULID), else a new one.

    Raises ``ValueError`` for a malformed ID, so nothing unvalidated reaches logs or the DB.
    """
    if request_id is None:
        request_id = new_ulid()
    elif not is_ulid(request_id):
        raise ValueError("request_id must be a ULID")
    token = _REQUEST_ID.set(request_id)
    try:
        yield request_id
    finally:
        _REQUEST_ID.reset(token)
