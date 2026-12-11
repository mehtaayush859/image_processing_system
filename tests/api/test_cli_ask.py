"""``sightguard ask`` against a stub API: what it sends, and that it prints plain text only."""

from __future__ import annotations

import io
import ssl
from collections.abc import Iterator
from pathlib import Path

import pytest
import trustme

from sightguard.auth import Scope, generate_key
from sightguard.cli import main
from tests.llm.fake_server import FakeServer, Reply, fake_server, json_reply

KEY, _ = generate_key("p" * 40, {Scope.ASK})  # the client never checks it; the stub records it
ASSET = "01JFAKE0000000000000000001"


@pytest.fixture
def api() -> Iterator[FakeServer]:
    with fake_server() as server:
        yield server


@pytest.fixture(autouse=True)
def with_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIGHTGUARD_API_KEY", KEY)


def answer(text: str, citations: list[object]) -> Reply:
    return json_reply(
        {"answer": text, "grounded": True, "citations": citations, "sources": 1, "rankers": []}
    )


def test_one_question(api: FakeServer, capsys: pytest.CaptureFixture[str]) -> None:
    api.reply = lambda _: answer(f"Due Friday [{ASSET}].", [ASSET])
    assert main(["ask", "when is it due?", "--url", api.url]) == 0
    assert capsys.readouterr().out == f"Due Friday [{ASSET}].\nSources: {ASSET}\n"
    [request] = api.received
    assert (request.method, request.path) == ("POST", "/v1/ask")
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.json() == {"question": "when is it due?"}


def test_output_is_plain_text_even_if_the_server_is_not_trusted(
    api: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    """SR-24 in depth: escape codes, links and junk citations from the server are dropped."""
    api.reply = lambda _: answer(
        "\x1b]0;pwned\x07ok https://evil.example/x", [ASSET, "not-an-id\x1b[2J", 7]
    )
    assert main(["ask", "q", "--url", api.url]) == 0
    out = capsys.readouterr().out
    assert out == f"ok [link removed]\nSources: {ASSET}\n"


def test_server_errors_are_shown_by_code(
    api: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    api.reply = lambda _: json_reply(
        {"error": {"code": "unavailable", "message": "no language model is configured"}}, 503
    )
    assert main(["ask", "q", "--url", api.url]) == 1
    assert capsys.readouterr().err == "error: unavailable: no language model is configured\n"


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(502, b"<html>bad gateway</html>"), "error: HTTP 502\n"),
        (Reply(200, b"not json"), "error: the server sent a malformed reply\n"),
        (json_reply([1]), "error: the server sent a malformed reply\n"),
    ],
)
def test_bad_replies_fail_cleanly(
    api: FakeServer, capsys: pytest.CaptureFixture[str], reply: Reply, message: str
) -> None:
    api.reply = lambda _: reply
    assert main(["ask", "q", "--url", api.url]) == 1
    assert capsys.readouterr().err == message


def test_redirects_are_not_followed(api: FakeServer) -> None:
    """The API key must not follow a redirect to another host."""
    api.reply = lambda _: Reply(307, b"", {"Location": "http://127.0.0.1:9/steal"})
    assert main(["ask", "q", "--url", api.url]) == 1
    assert len(api.received) == 1


def test_interactive_mode_asks_until_an_empty_line(
    api: FakeServer, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = iter(
        [answer("first", []), json_reply({"error": {"code": "busy", "message": "x"}}, 503)]
    )
    api.reply = lambda _: next(replies)
    monkeypatch.setattr("sys.stdin", io.StringIO("one\ntwo\n\nnever asked\n"))
    assert main(["ask", "--url", api.url]) == 0
    captured = capsys.readouterr()
    assert "first" in captured.out
    assert "error: busy: x" in captured.err  # an error does not end the session
    assert [r.json()["question"] for r in api.received] == ["one", "two"]


def test_interactive_mode_ends_on_eof(api: FakeServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert main(["ask", "--url", api.url]) == 0
    assert api.received == []


@pytest.mark.parametrize(
    "url", ["http://api.example.com", "ftp://127.0.0.1", "127.0.0.1:8000", "http://"]
)
def test_refuses_plaintext_off_loopback_and_odd_urls(
    url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["ask", "q", "--url", url]) == 1
    assert capsys.readouterr().err.startswith("error: --url must")


def test_needs_a_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("SIGHTGUARD_API_KEY")
    assert main(["ask", "q"]) == 1
    assert "SIGHTGUARD_API_KEY" in capsys.readouterr().err


def test_unreachable_api(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ask", "q", "--url", "http://127.0.0.1:9"]) == 1
    assert capsys.readouterr().err.startswith("error: cannot reach http://127.0.0.1:9/v1/ask")


def test_https_with_a_private_ca(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ca = trustme.CA()
    server_tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ca.issue_cert("127.0.0.1").configure_cert(server_tls)
    ca_file = tmp_path / "ca.pem"
    ca.cert_pem.write_to_path(str(ca_file))
    with fake_server(server_tls) as api:
        api.reply = lambda _: answer("over tls", [])
        assert main(["ask", "q", "--url", api.url, "--ca-cert", str(ca_file)]) == 0
        assert capsys.readouterr().out == "over tls\n"
        assert main(["ask", "q", "--url", api.url]) == 1  # unknown CA: refused, not ignored
        assert "CERTIFICATE_VERIFY_FAILED" in capsys.readouterr().err
