"""ULIDs: server-generated, time-sortable, 80 random bits, safe to use as file names."""

from __future__ import annotations

import pytest

from sightguard.ids import is_ulid, new_ulid


def test_format_is_26_crockford_chars() -> None:
    value = new_ulid()
    assert len(value) == 26
    assert is_ulid(value)
    assert not set(value) & set("ILOU")  # Crockford base32 skips ambiguous letters


def test_ids_are_unique() -> None:
    assert len({new_ulid() for _ in range(10_000)}) == 10_000


def test_ids_sort_by_creation_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.time_ns", lambda: 1_700_000_000_000 * 1_000_000)
    earlier = new_ulid()
    monkeypatch.setattr("time.time_ns", lambda: 1_700_000_000_001 * 1_000_000)
    assert earlier < new_ulid()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "../../etc/passwd",
        "01ARZ3NDEKTSV4RRFFQ69G5FA",  # 25 chars
        "01ARZ3NDEKTSV4RRFFQ69G5FAVX",  # 27 chars
        "01arz3ndektsv4rrffq69g5fav",  # lower case
        "01ARZ3NDEKTSV4RRFFQ69G5FAU",  # U is not Crockford
        "81ARZ3NDEKTSV4RRFFQ69G5FAV",  # first char > 7 overflows 128 bits
        "01ARZ3NDEKTSV4RRFFQ69G5FAV\n",
    ],
)
def test_rejects_non_ulids(text: str) -> None:
    assert not is_ulid(text)
