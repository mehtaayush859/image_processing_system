"""Local blob store: ULID keys only, atomic private writes, idempotent delete."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import new_ulid
from sightguard.storage.blobs import LocalBlobStore


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path / "blobs")


def test_round_trip_and_delete(store: LocalBlobStore) -> None:
    key = new_ulid()
    store.put(key, b"png bytes")
    assert store.get(key) == b"png bytes"
    store.delete(key)
    store.delete(key)  # idempotent
    with pytest.raises(SightGuardError) as exc:
        store.get(key)
    assert exc.value.code is ErrorCode.INTERNAL


def test_files_are_private_and_no_temp_files_remain(store: LocalBlobStore) -> None:
    key = new_ulid()
    store.put(key, b"x")
    files = [p for p in store.root.rglob("*") if p.is_file()]
    assert [p.name for p in files] == [key]
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(store.root.stat().st_mode) == 0o700


@pytest.mark.parametrize("key", ["../../etc/passwd", "/etc/passwd", "a" * 26, "", "..", "x/../y"])
def test_non_ulid_keys_never_become_paths(store: LocalBlobStore, key: str) -> None:
    for call in (store.get, store.delete):
        with pytest.raises(ValueError, match="ULID"):
            call(key)
    with pytest.raises(ValueError, match="ULID"):
        store.put(key, b"x")


def test_write_failure_is_unavailable_and_leaves_nothing(store: LocalBlobStore) -> None:
    key = new_ulid()
    shard = store.root / key[-2:]
    shard.mkdir()
    shard.chmod(0o500)  # read-only directory: the temp file cannot be created
    try:
        with pytest.raises(SightGuardError) as exc:
            store.put(key, b"x")
        assert exc.value.code is ErrorCode.UNAVAILABLE
        assert list(shard.iterdir()) == []
    finally:
        shard.chmod(0o700)
