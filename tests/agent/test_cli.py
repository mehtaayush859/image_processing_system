"""``sightguard agent`` end to end over HTTP: one stub plays both Ollama and the REST API."""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from sightguard.agent.cli import FileSink
from sightguard.auth import Scope, generate_key
from sightguard.cli import main
from sightguard.tools.api import Png
from tests.images import marker_png
from tests.llm.fake_server import FakeServer, Received, Reply, fake_server, json_reply, ollama_reply
from tests.tools.fakes import ASSET, asset_record

KEY, _ = generate_key("p" * 40, {Scope.SEARCH, Scope.ASSETS_READ, Scope.TRANSFORM})

type Model = Callable[[int], Reply]  # number of the chat call (0-based) → the model's reply


def tool_call(name: str, arguments: dict[str, Any]) -> Reply:
    """An Ollama reply whose message asks for one tool call."""
    call = {"function": {"name": name, "arguments": arguments}}
    return ollama_reply("", message={"role": "assistant", "content": "", "tool_calls": [call]})


def routes(model: Model) -> Callable[[Received], Reply]:
    chats = [0]

    def reply(request: Received) -> Reply:
        if request.path == "/api/chat":
            chats[0] += 1
            return model(chats[0] - 1)
        if request.path == "/v1/search":
            hit = {"asset": asset_record(), "score": 0.5, "vector_rank": None, "keyword_rank": 1}
            return json_reply({"items": [hit], "rankers": ["keyword"]})
        if request.path == f"/v1/assets/{ASSET}/content":
            return Reply(200, marker_png(), {"Content-Type": "image/png"})
        if request.path == "/v1/transform":
            return json_reply({"image": base64.b64encode(marker_png((8, 4))).decode()})
        return json_reply({"error": {"code": "not_found", "message": "no such route"}}, 404)

    return reply


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeServer]:
    with fake_server() as s:
        monkeypatch.setenv("SIGHTGUARD_API_KEY", KEY)
        monkeypatch.setenv("SIGHTGUARD_LLM__PROVIDER", "ollama")
        monkeypatch.setenv("SIGHTGUARD_LLM__BASE_URL", s.url)
        yield s


def chats(server: FakeServer) -> list[dict[str, object]]:
    return [r.json() for r in server.received if r.path == "/api/chat"]


def offered(chat: dict[str, object]) -> list[str]:
    tools = chat["tools"]
    assert isinstance(tools, list)
    return [t["function"]["name"] for t in tools]


def test_search_and_answer(server: FakeServer, capsys: pytest.CaptureFixture[str]) -> None:
    server.reply = routes(
        lambda n: (
            tool_call("search_images", {"query": "whiteboard"})
            if n == 0
            else ollama_reply(f"Found it [{ASSET}] https://evil.example/x")
        )
    )
    assert main(["agent", "find my whiteboard", "--url", server.url]) == 0
    assert capsys.readouterr().out == (
        f"Found it [{ASSET}] [link removed]\nSources: {ASSET}\n  [search_images: ok]\n"
    )
    [search] = [r for r in server.received if r.path == "/v1/search"]
    assert search.headers["Authorization"] == f"Bearer {KEY}"
    first, _ = chats(server)
    # Without --output-dir the image tools are not even offered.
    assert offered(first) == ["search_images", "get_asset_info", "get_scan_report", "ask_images"]


def test_image_tools_are_declined_without_a_terminal(
    server: FakeServer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """SR-28: piped stdin cannot approve a side effect, so nothing is fetched or written."""
    server.reply = routes(
        lambda n: tool_call("make_thumbnail", {"asset_id": ASSET}) if n == 0 else ollama_reply("ok")
    )
    assert main(["agent", "thumbnail it", "--output-dir", str(tmp_path), "--url", server.url]) == 0
    captured = capsys.readouterr()
    assert "[make_thumbnail: declined]" in captured.out
    assert "confirmation needs a terminal" in captured.err
    assert list(tmp_path.iterdir()) == []
    assert not [r for r in server.received if r.path.startswith("/v1/")]
    assert "make_thumbnail" in offered(chats(server)[0])


def test_confirmed_image_is_written_without_overwriting(
    server: FakeServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "y")
    existing = tmp_path / f"{ASSET}-transform_image-1.png"
    existing.write_bytes(b"keep me")
    server.reply = routes(
        lambda n: (
            tool_call("transform_image", {"asset_id": ASSET, "grayscale": True})
            if n == 0
            else ollama_reply("done")
        )
    )
    args = ["agent", "grayscale it", "--output-dir", str(tmp_path), "--url", server.url]
    assert main(args) == 0
    saved = f"{ASSET}-transform_image-2.png"
    assert f"[transform_image: ok -> {saved}]" in capsys.readouterr().out
    assert existing.read_bytes() == b"keep me"
    assert (tmp_path / saved).read_bytes() == marker_png((8, 4))
    [transform] = [r for r in server.received if r.path == "/v1/transform"]
    assert b'{"ops":[{"op":"grayscale"}]}' in transform.body


def test_each_line_is_its_own_session(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("first task\nsecond task\n"))
    server.reply = routes(lambda n: ollama_reply(f"answer {n}"))
    assert main(["agent", "--url", server.url]) == 0
    assert capsys.readouterr().out.count("answer") == 2
    first, second = chats(server)
    assert "first task" not in json.dumps(second)  # nothing carries over between tasks
    assert first["messages"] != second["messages"]


def test_a_stopped_session_exits_non_zero(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SIGHTGUARD_AGENT__MAX_STEPS", "2")
    server.reply = routes(lambda n: tool_call("search_images", {"query": f"q{n}"}))
    assert main(["agent", "loop forever", "--url", server.url]) == 1
    assert "Stopped before finishing (max steps)." in capsys.readouterr().out


def test_model_down_is_an_error(server: FakeServer, capsys: pytest.CaptureFixture[str]) -> None:
    server.reply = lambda _: Reply(500, b"boom")
    assert main(["agent", "x", "--url", server.url]) == 1
    assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"SIGHTGUARD_API_KEY": ""}, "set SIGHTGUARD_API_KEY"),
        ({"SIGHTGUARD_LLM__PROVIDER": "none"}, "set SIGHTGUARD_LLM__PROVIDER"),
    ],
)
def test_configuration_errors(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    env: dict[str, str],
    message: str,
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert main(["agent", "x", "--url", server.url]) == 1
    assert message in capsys.readouterr().err
    assert server.received == []


def test_url_rules_apply(server: FakeServer, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["agent", "x", "--url", "http://example.com"]) == 1
    assert "--url" in capsys.readouterr().err


def test_output_dir_must_exist(server: FakeServer, tmp_path: Path) -> None:
    assert main(["agent", "x", "--output-dir", str(tmp_path / "nope"), "--url", server.url]) == 1


def test_file_sink_never_builds_a_path_from_a_non_id(tmp_path: Path) -> None:
    image = Png(marker_png(), 40, 20)
    with pytest.raises(ValueError, match="ULID"):
        FileSink(tmp_path)("../escape", "transform_image", image)
    assert list(tmp_path.iterdir()) == []
