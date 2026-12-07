"""Token-bucket rate limiting (SR-12): burst, refill, independent keys, bounded memory."""

from __future__ import annotations

import pickle

import pytest

from sightguard.errors import ErrorCode, RateLimitedError
from sightguard.ratelimit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def limiter(
    per_minute: int = 60, burst: int = 3, max_entries: int = 100
) -> tuple[RateLimiter, FakeClock]:
    clock = FakeClock()
    return RateLimiter(per_minute, burst, max_entries=max_entries, clock=clock), clock


def test_allows_burst_then_limits() -> None:
    rl, _ = limiter(burst=3)
    for _ in range(3):
        rl.acquire("ip-a")
    with pytest.raises(RateLimitedError) as exc:
        rl.acquire("ip-a")
    assert exc.value.code is ErrorCode.RATE_LIMITED
    assert exc.value.retry_after == 1  # 60/min refills one token per second


def test_tokens_refill_over_time() -> None:
    rl, clock = limiter(per_minute=60, burst=2)
    rl.acquire("k")
    rl.acquire("k")
    clock.now += 1.0
    rl.acquire("k")
    with pytest.raises(RateLimitedError):
        rl.acquire("k")


def test_refill_never_exceeds_burst() -> None:
    rl, clock = limiter(per_minute=60, burst=2)
    clock.now += 3600
    rl.acquire("k")
    rl.acquire("k")
    with pytest.raises(RateLimitedError):
        rl.acquire("k")


def test_keys_are_independent() -> None:
    rl, _ = limiter(burst=1)
    rl.acquire("a")
    rl.acquire("b")
    with pytest.raises(RateLimitedError):
        rl.acquire("a")


def test_retry_after_rounds_up() -> None:
    rl, _ = limiter(per_minute=1, burst=1)
    rl.acquire("k")
    with pytest.raises(RateLimitedError) as exc:
        rl.acquire("k")
    assert exc.value.retry_after == 60


def test_memory_is_bounded() -> None:
    rl, _ = limiter(burst=1, max_entries=10)
    for i in range(1000):
        rl.acquire(f"ip-{i}")
    assert len(rl) == 10


def test_eviction_drops_least_recently_used() -> None:
    rl, _ = limiter(burst=1, max_entries=2)
    rl.acquire("old")
    rl.acquire("recent")
    rl.acquire("new")  # evicts "old", whose bucket was empty
    rl.acquire("old")  # fresh bucket again
    with pytest.raises(RateLimitedError):
        rl.acquire("new")


@pytest.mark.parametrize(("per_minute", "burst"), [(0, 1), (1, 0), (-5, 3)])
def test_rejects_non_positive_settings(per_minute: int, burst: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(per_minute, burst)


def test_error_survives_pickling() -> None:
    """Errors cross the sandbox process boundary by pickle; the subclass must too."""
    err = pickle.loads(pickle.dumps(RateLimitedError(7)))  # noqa: S301  # our own object
    assert (err.code, err.retry_after) == (ErrorCode.RATE_LIMITED, 7)
