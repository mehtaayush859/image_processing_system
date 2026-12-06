"""Characterization tests for the legacy interactive client, driven with scripted input."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from sightguard.legacy.client import GrpcImageClient
from tests.conftest import decode, make_png

WHITE = (255, 255, 255)


@pytest.fixture
def image_path(tmp_path: Path) -> Path:
    path = tmp_path / "in.png"
    path.write_bytes(make_png())
    return path


def run(target: str, out_dir: Path, answers: list[str]) -> GrpcImageClient:
    it: Iterator[str] = iter(answers)
    client = GrpcImageClient(target, output_dir=out_dir, input_fn=lambda _prompt: next(it))
    client.interactive_loop()
    return client


def test_full_session_writes_processed_image_and_thumbnail(
    server_target: str, image_path: Path, tmp_path: Path
) -> None:
    answers = [str(image_path), "1", "2", "4", "5", "8", "6", "8", "6", "yes", "done"]
    run(server_target, tmp_path, answers)
    out = decode((tmp_path / "final_processed_image.png").read_bytes())
    assert (out.size, out.mode) == ((6, 8), "L")
    assert (tmp_path / "final_thumbnail.png").exists()


def test_reprompts_until_path_exists(
    server_target: str, image_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(server_target, tmp_path, ["missing.png", str(tmp_path), str(image_path), "done"])
    printed = capsys.readouterr().out
    assert "File not found" in printed
    assert "Error:" in printed  # directory -> OSError branch
    assert (tmp_path / "final_processed_image.png").exists()


def test_custom_thumbnail_with_invalid_then_valid_input(
    server_target: str, image_path: Path, tmp_path: Path
) -> None:
    answers = [str(image_path), "6", "maybe", "no", "x", "no", "10", "10", "9", "done"]
    run(server_target, tmp_path, answers)
    assert decode((tmp_path / "final_thumbnail.png").read_bytes()).size == (10, 5)


def test_rotate_left_and_custom_rotate(
    server_target: str, image_path: Path, tmp_path: Path
) -> None:
    run(server_target, tmp_path, [str(image_path), "7", "done"])
    assert decode((tmp_path / "final_processed_image.png").read_bytes()).size == (20, 40)
    run(server_target, tmp_path, [str(image_path), "3", "180", "done"])
    assert decode((tmp_path / "final_processed_image.png").read_bytes()).size == (40, 20)


def test_server_error_is_printed_and_nothing_written(
    server_target: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    run(server_target, tmp_path, [str(bad), "done"])
    assert "Error from server" in capsys.readouterr().out
    assert not (tmp_path / "final_processed_image.png").exists()


@pytest.mark.xfail(reason="Audit B1: 'Rotate Right' sends +90, which Pillow rotates left; M1")
def test_rotate_right_turns_image_clockwise(
    server_target: str, image_path: Path, tmp_path: Path
) -> None:
    run(server_target, tmp_path, [str(image_path), "8", "done"])
    out = decode((tmp_path / "final_processed_image.png").read_bytes())
    assert out.getpixel((19, 0)) == WHITE  # clockwise: top-left -> top-right


@pytest.mark.xfail(reason="Audit B2: one rotate_degrees field shared by all rotate ops; M1")
def test_each_rotate_keeps_its_own_angle(
    server_target: str, image_path: Path, tmp_path: Path
) -> None:
    run(server_target, tmp_path, [str(image_path), "3", "90", "3", "180", "done"])
    out = decode((tmp_path / "final_processed_image.png").read_bytes())
    assert out.size == (20, 40)  # 90 + 180 = 270 degrees -> portrait
