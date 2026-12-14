"""In-process token-bucket rate limiting (SR-12).

Each key (a client IP or an API-key id) owns a bucket of ``burst`` tokens that refills at
``per_minute / 60`` tokens per second; a request spends one token or is refused with a
``Retry-After`` hint. Buckets live in an insertion-ordered dict used as an LRU, capped at
``max_entries`` so a flood of distinct IPs cannot grow memory without bound.

Limitation: state is per process. Several replicas each allow the full rate; a shared store
(Postgres or Redis) is the fix once the service scales out (backlog).
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, PositiveInt

from sightguard.errors import RateLimitedError

DEFAULT_MAX_ENTRIES = 10_000


class RateLimits(BaseModel):
    """Configured from ``SIGHTGUARD_RATE_LIMITS__*``. The IP limit applies before authentication."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ip_per_minute: PositiveInt = 300
    ip_burst: PositiveInt = 60
    key_per_minute: PositiveInt = 120
    key_burst: PositiveInt = 30


class RateLimiter:
    def __init__(
        self,
        per_minute: float,  # may be below 1, e.g. 5 an hour = 5 / 60
        burst: int,
        *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if per_minute <= 0 or burst <= 0 or max_entries <= 0:
            raise ValueError("rate limits must be positive")
        self._rate = per_minute / 60.0  # tokens per second
        self._burst = float(burst)
        self._max_entries = max_entries
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last update)
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._buckets)

    def acquire(self, key: str) -> None:
        """Spend one token for ``key`` or raise ``RateLimitedError``."""
        with self._lock:
            now = self._clock()
            # pop + re-insert moves the key to the end: the dict's first key is the LRU one.
            tokens, last = self._buckets.pop(key, (self._burst, now))
            tokens = min(self._burst, tokens + (now - last) * self._rate)
            allowed = tokens >= 1.0
            self._buckets[key] = (tokens - 1.0 if allowed else tokens, now)
            while len(self._buckets) > self._max_entries:
                del self._buckets[next(iter(self._buckets))]
        if not allowed:
            raise RateLimitedError(retry_after=math.ceil((1.0 - tokens) / self._rate))
