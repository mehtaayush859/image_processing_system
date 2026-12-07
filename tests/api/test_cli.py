"""New cross-platform CLI (replaces the original interactive client)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sightguard.auth import ApiKeyRecord, KeyStore
from sightguard.cli import main
from tests.api.conftest import PEPPER, Keys
from tests.images import decode, disallowed_formats, marker_png, white_corner


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "in.png"
    path.write_bytes(marker_png())
    return path


@pytest.fixture
def with_key(monkeypatch: pytest.MonkeyPatch, keys: Keys) -> None:
    monkeypatch.setenv("SIGHTGUARD_API_KEY", keys.transform)


@pytest.mark.usefixtures("with_key")
def test_transform_end_to_end(grpc_target: str, photo: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.png"
    code = main(
        ["transform", str(photo), "-o", str(out), "--target", grpc_target,
         "--op", "rotate:90", "--op", "grayscale", "--thumbnail", "8x8"]
    )  # fmt: skip
    assert code == 0
    assert white_corner(decode(out.read_bytes())) == (19, 0)
    assert decode((tmp_path / "out.thumb.png").read_bytes()).size == (4, 8)


@pytest.mark.parametrize(
    "op", ["rotate:abc", "resize:10", "resize:axb", "sharpen", "flip:diagonal"]
)
def test_bad_op_is_a_usage_error_not_a_crash(
    op: str, photo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """B7: invalid numbers no longer raise ValueError tracebacks."""
    with pytest.raises(SystemExit) as exc:
        main(["transform", str(photo), "-o", str(tmp_path / "o.png"), "--op", op])
    assert exc.value.code == 2
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.usefixtures("with_key")
def test_refuses_to_overwrite(grpc_target: str, photo: Path, tmp_path: Path) -> None:
    """Audit S10: no silent overwrite of existing files."""
    out = tmp_path / "out.png"
    out.write_bytes(b"keep me")
    assert main(["transform", str(photo), "-o", str(out), "--target", grpc_target]) == 1
    assert out.read_bytes() == b"keep me"
    assert main(["transform", str(photo), "-o", str(out), "--target", grpc_target, "--force"]) == 0


def test_requires_api_key_from_env(
    monkeypatch: pytest.MonkeyPatch, photo: Path, tmp_path: Path
) -> None:
    monkeypatch.delenv("SIGHTGUARD_API_KEY", raising=False)
    assert main(["transform", str(photo), "-o", str(tmp_path / "o.png")]) == 1


@pytest.mark.usefixtures("with_key")
def test_server_error_is_reported_with_code(
    grpc_target: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "x.gif"
    src.write_bytes(disallowed_formats()["gif"])
    assert (
        main(["transform", str(src), "-o", str(tmp_path / "o.png"), "--target", grpc_target]) == 1
    )
    assert "unsupported_format" in capsys.readouterr().err


def test_keys_create(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("SIGHTGUARD_API_KEY_PEPPER", PEPPER)
    assert main(["keys", "create", "--scope", "transform", "--expires-days", "30"]) == 0
    out = json.loads(capsys.readouterr().out)
    record = ApiKeyRecord.model_validate(out["record"])
    principal = KeyStore.from_records(PEPPER, [record]).authenticate(f"Bearer {out['key']}")
    assert principal.key_id == record.id
    assert record.expires_at is not None


@pytest.mark.usefixtures("with_key")
def test_missing_input_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["transform", str(tmp_path / "nope.png"), "-o", str(tmp_path / "o.png")]) == 1
    assert "cannot read" in capsys.readouterr().err
