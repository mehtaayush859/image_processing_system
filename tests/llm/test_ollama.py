"""OllamaProvider against a local fake server: what goes on the wire, and failing closed."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.factory import build_provider
from sightguard.llm.ollama import MAX_RESPONSE_BYTES, OllamaProvider
from sightguard.llm.provider import ChatMessage, Role, ToolCall, ToolSpec
from sightguard.llm.settings import LlmSettings
from sightguard.llm.traced import TracedProvider
from tests.llm.fake_server import FakeServer, Received, Reply, fake_server, json_reply, ollama_reply

MESSAGES = [ChatMessage(Role.SYSTEM, "be brief"), ChatMessage(Role.USER, "hi")]


@pytest.fixture
def server() -> Iterator[FakeServer]:
    with fake_server() as s:
        yield s


def provider(server: FakeServer, **overrides: object) -> OllamaProvider:
    return OllamaProvider(LlmSettings(provider="ollama", base_url=server.url, **overrides))  # type: ignore[arg-type]


def unavailable(p: OllamaProvider) -> None:
    with pytest.raises(SightGuardError) as info:
        p.complete(MESSAGES, 64)
    assert info.value.code is ErrorCode.UNAVAILABLE
    assert info.value.message == "the language model is unavailable"  # nothing from upstream


def test_sends_one_deterministic_non_streaming_chat(server: FakeServer) -> None:
    server.reply = lambda _: ollama_reply("hello")
    completion = provider(server, model="qwen3:1.7b").complete(MESSAGES, 64)
    assert completion.text == "hello"
    assert (completion.prompt_tokens, completion.output_tokens) == (120, 7)
    [request] = server.received
    assert (request.method, request.path) == ("POST", "/api/chat")
    assert request.json() == {
        "model": "qwen3:1.7b",
        "messages": [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi"},
        ],
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0, "seed": 42, "num_predict": 64, "num_ctx": 8192},
    }


def test_thinking_is_never_part_of_the_answer(server: FakeServer) -> None:
    reply = ollama_reply("42", message={"role": "assistant", "content": "42", "thinking": "hmm"})
    server.reply = lambda _: reply
    assert provider(server).complete(MESSAGES, 64).text == "42"


def test_token_counts_are_optional(server: FakeServer) -> None:
    server.reply = lambda _: json_reply({"message": {"content": "x"}, "done": True})
    completion = provider(server).complete(MESSAGES, 64)
    assert (completion.prompt_tokens, completion.output_tokens) == (None, None)


@pytest.mark.parametrize(
    "reply",
    [
        json_reply({"error": "model 'qwen3:4b' not found"}, status=404),
        json_reply({"error": "server busy"}, status=503),
        Reply(200, b"not json"),
        Reply(200, b"\xff\xfe"),
        json_reply([1, 2]),
        json_reply({"message": {"content": 7}, "done": True}),
        json_reply({"message": {"content": "partial"}, "done": False}),
        json_reply({"message": "text", "done": True}),
        Reply(200, b'{"pad": "' + b"x" * MAX_RESPONSE_BYTES + b'"}'),
    ],
)
def test_every_bad_reply_fails_closed(server: FakeServer, reply: Reply) -> None:
    server.reply = lambda _: reply
    unavailable(provider(server))


def test_redirects_are_refused(server: FakeServer) -> None:
    """A redirect could carry the prompt (the user's image text) to another host."""

    def redirect(request: Received) -> Reply:
        if request.path == "/api/chat":
            return Reply(307, b"", {"Location": f"{server.url}/elsewhere"})
        return ollama_reply("followed")

    server.reply = redirect
    unavailable(provider(server))
    assert [r.path for r in server.received] == ["/api/chat"]


def test_environment_proxies_are_ignored(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens: would fail if used
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    server.reply = lambda _: ollama_reply("direct")
    assert provider(server).complete(MESSAGES, 64).text == "direct"


def test_connection_refused_is_unavailable() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again before use: nothing listens there
    unavailable(OllamaProvider(LlmSettings(provider="ollama", base_url=f"http://127.0.0.1:{port}")))


def test_a_silent_server_times_out() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()  # accepts the connection but never answers
        port = listener.getsockname()[1]
        settings = LlmSettings(
            provider="ollama", base_url=f"http://127.0.0.1:{port}", timeout_seconds=0.2
        )
        unavailable(OllamaProvider(settings))


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:11434",  # plaintext off loopback
        "http://ollama.example.com",
        "ftp://127.0.0.1",
        "file:///etc/passwd",
        "http://user:pw@127.0.0.1:11434",
        "http://127.0.0.1:11434/?x=1",
        "127.0.0.1:11434",
    ],
)
def test_base_url_must_be_tls_off_loopback_and_plain(url: str) -> None:
    with pytest.raises(ValidationError):
        LlmSettings(provider="ollama", base_url=url)


@pytest.mark.parametrize(
    "url", ["http://localhost:11434", "http://[::1]:11434", "https://llm.example.com"]
)
def test_allowed_base_urls(url: str) -> None:
    assert LlmSettings(provider="ollama", base_url=url).base_url == url


def test_plaintext_reaches_only_a_listed_internal_host() -> None:
    """M15: the production API reaches Ollama as ``http://ollama:11434`` on an internal network."""
    allowed = LlmSettings(
        provider="ollama", base_url="http://ollama:11434", plaintext_hosts=["ollama"]
    )
    assert allowed.base_url == "http://ollama:11434"
    with pytest.raises(ValidationError):  # listing is required: a bare name is not loopback
        LlmSettings(provider="ollama", base_url="http://ollama:11434")
    with pytest.raises(ValidationError):  # the list names hosts exactly, not by suffix
        LlmSettings(
            provider="ollama", base_url="http://ollama.evil.com", plaintext_hosts=["ollama"]
        )


@pytest.mark.parametrize(
    "host", ["ollama.example.com", "10.0.0.5", "", "-ollama", "Ollama", "a" * 64, "llm_1"]
)
def test_plaintext_hosts_are_single_label_names(host: str) -> None:
    # A dotted name could resolve through public DNS and an IP could be anywhere: neither is
    # an internal compose service, so plaintext to it is refused when it is listed.
    with pytest.raises(ValidationError):
        LlmSettings(plaintext_hosts=[host])


def test_the_factory_builds_only_what_is_configured() -> None:
    assert build_provider(LlmSettings()) is None
    built = build_provider(LlmSettings(provider="ollama", model="qwen3:0.6b"))
    assert isinstance(built, TracedProvider)  # every model call is traced and counted (M9)
    assert built.model == "qwen3:0.6b"


WEATHER = ToolSpec(
    "get_weather",
    "Current weather for a city",
    {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
)


def test_offers_tools_and_parses_tool_calls(server: FakeServer) -> None:
    """Wire format per docs.ollama.com/capabilities/tool-calling (read 2026-12-10)."""
    calls = [{"function": {"name": "get_weather", "arguments": {"city": "Oslo"}}}]
    server.reply = lambda _: ollama_reply(
        "", message={"role": "assistant", "content": "", "tool_calls": calls}
    )
    completion = provider(server).complete(MESSAGES, 64, [WEATHER])
    assert completion.text == ""
    assert completion.tool_calls == (ToolCall("get_weather", {"city": "Oslo"}),)
    assert server.received[0].json()["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Current weather for a city",
                "parameters": WEATHER.parameters,
            },
        }
    ]


def test_no_tools_key_without_tools(server: FakeServer) -> None:
    server.reply = lambda _: ollama_reply("hi")
    provider(server).complete(MESSAGES, 64)
    assert "tools" not in server.received[0].json()


def test_replays_tool_turns_in_the_history(server: FakeServer) -> None:
    server.reply = lambda _: ollama_reply("sunny")
    history = [
        *MESSAGES,
        ChatMessage(Role.ASSISTANT, "", tool_calls=(ToolCall("get_weather", {"city": "Oslo"}),)),
        ChatMessage(Role.TOOL, "sunny, 3 C", tool_name="get_weather"),
    ]
    provider(server).complete(history, 64, [WEATHER])
    messages = server.received[0].json()["messages"]
    assert isinstance(messages, list)
    assert messages[2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": {"city": "Oslo"}},
                }
            ],
        },
        {"role": "tool", "content": "sunny, 3 C", "tool_name": "get_weather"},
    ]


@pytest.mark.parametrize(
    "calls",
    [
        "not a list",
        ["not an object"],
        [{"function": "get_weather"}],
        [{"function": {"name": 7, "arguments": {}}}],
        [{"function": {"name": "get_weather", "arguments": '{"city": "Oslo"}'}}],  # string args
        [{"function": {"name": "get_weather"}}],
    ],
)
def test_malformed_tool_calls_fail_closed(server: FakeServer, calls: object) -> None:
    server.reply = lambda _: ollama_reply(
        "", message={"role": "assistant", "content": "", "tool_calls": calls}
    )
    unavailable(provider(server))
