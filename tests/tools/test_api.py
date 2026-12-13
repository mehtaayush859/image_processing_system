"""``ApiClient`` and ``RestImageApi`` against a stub API: what goes on the wire, failing cleanly."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from email.parser import BytesParser
from email.policy import HTTP

import pytest

from sightguard.auth import Scope, generate_key
from sightguard.client import JSON_REPLY_LIMIT, ApiClient, ApiError, api_base
from sightguard.telemetry.tracing import span
from sightguard.tools.api import RestImageApi
from tests.images import marker_png
from tests.llm.fake_server import FakeServer, Received, Reply, fake_server, json_reply
from tests.tools.fakes import ASSET

KEY, _ = generate_key("p" * 40, {Scope.SEARCH})  # the stub records it; never verified


@pytest.fixture
def server() -> Iterator[FakeServer]:
    with fake_server() as s:
        yield s


def rest(server: FakeServer) -> RestImageApi:
    return RestImageApi(ApiClient(server.url, KEY))


def multipart(request: Received) -> dict[str, bytes]:
    head = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    message = BytesParser(policy=HTTP).parsebytes(head + request.body)
    parts: dict[str, bytes] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        assert isinstance(name, str)
        assert isinstance(payload, bytes)
        parts[name] = payload
    return parts


def test_search_sends_the_key_and_json(server: FakeServer) -> None:
    server.reply = lambda _: json_reply({"items": [], "rankers": ["keyword"]})
    assert rest(server).search("roadmap", 3) == {"items": [], "rankers": ["keyword"]}
    [request] = server.received
    assert (request.method, request.path) == ("POST", "/v1/search")
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.json() == {"query": "roadmap", "limit": 3}


@pytest.mark.parametrize(
    ("call", "path"),
    [
        (lambda api: api.asset(ASSET), f"/v1/assets/{ASSET}"),
        (lambda api: api.scan_report(ASSET), f"/v1/assets/{ASSET}/scan"),
    ],
)
def test_get_routes(server: FakeServer, call: object, path: str) -> None:
    server.reply = lambda _: json_reply({"id": ASSET})
    assert call(rest(server)) == {"id": ASSET}  # type: ignore[operator]
    assert [(r.method, r.path) for r in server.received] == [("GET", path)]


def test_ask(server: FakeServer) -> None:
    server.reply = lambda _: json_reply({"answer": "x"})
    rest(server).ask("when?")
    assert server.received[0].json() == {"question": "when?"}


def test_transform_downloads_then_posts_multipart(server: FakeServer) -> None:
    source, out, thumb = marker_png((40, 20)), marker_png((20, 10)), marker_png((8, 4))

    def reply(request: Received) -> Reply:
        if request.method == "GET":
            return Reply(200, source, {"Content-Type": "image/png"})
        return json_reply(
            {
                "image": base64.b64encode(out).decode(),
                "thumbnail": base64.b64encode(thumb).decode(),
                "width": 20,
                "height": 10,
            }
        )

    server.reply = reply
    spec = {"ops": [{"op": "grayscale"}], "thumbnail": {"max_width": 8, "max_height": 8}}
    image, thumbnail = rest(server).transform(ASSET, spec)
    assert (image.data, image.width, image.height) == (out, 20, 10)
    assert thumbnail is not None
    assert (thumbnail.width, thumbnail.height) == (8, 4)
    download, post = server.received
    assert (download.method, download.path) == ("GET", f"/v1/assets/{ASSET}/content")
    assert (post.method, post.path) == ("POST", "/v1/transform")
    fields = multipart(post)
    assert fields["image"] == source
    assert json.loads(fields["spec"]) == spec


@pytest.mark.parametrize(
    "image",
    [
        7,
        "not base64!",
        base64.b64encode(b"GIF89a....").decode(),
        base64.b64encode(b"\x89PNG").decode(),
    ],
)
def test_transform_rejects_a_reply_that_is_not_a_png(server: FakeServer, image: object) -> None:
    def reply(request: Received) -> Reply:
        if request.method == "GET":
            return Reply(200, marker_png())
        return json_reply({"image": image, "thumbnail": None, "width": 1, "height": 1})

    server.reply = reply
    with pytest.raises(ApiError) as info:
        rest(server).transform(ASSET, {"ops": []})
    assert info.value.code == "bad_reply"


def test_server_errors_keep_their_code_and_are_sanitised(server: FakeServer) -> None:
    server.reply = lambda _: json_reply(
        {"error": {"code": "not_found", "message": "no such asset\x1b[2J https://x.example"}}, 404
    )
    with pytest.raises(ApiError) as info:
        rest(server).asset(ASSET)
    assert (info.value.code, info.value.status) == ("not_found", 404)
    assert info.value.message == "no such asset [link removed]"
    assert str(info.value) == "not_found: no such asset [link removed]"


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (Reply(502, b"<html>bad gateway</html>"), "http_error"),
        (json_reply({"error": {"code": 1, "message": []}}, 500), "http_error"),
        (Reply(200, b"not json"), "bad_reply"),
        (json_reply([1]), "bad_reply"),
        (Reply(200, b'{"x": "' + b"a" * JSON_REPLY_LIMIT + b'"}'), "reply_too_large"),
        (Reply(307, b"", {"Location": "http://127.0.0.1:9/steal"}), "http_error"),
    ],
)
def test_bad_replies_fail_with_a_code(server: FakeServer, reply: Reply, code: str) -> None:
    server.reply = lambda _: reply
    with pytest.raises(ApiError) as info:
        rest(server).asset(ASSET)
    assert info.value.code == code
    assert len(server.received) == 1  # a redirect is never followed


def test_unreachable() -> None:
    with pytest.raises(ApiError) as info:
        RestImageApi(ApiClient("http://127.0.0.1:9", KEY)).asset(ASSET)
    assert info.value.code == "unreachable"


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com",
        "ftp://127.0.0.1",
        "127.0.0.1:8000",
        "http://",
        "http://user:pw@127.0.0.1",
        "http://127.0.0.1/?x=1",
    ],
)
def test_base_url_rules(url: str) -> None:
    with pytest.raises(ValueError, match="--url must"):
        api_base(url)


def test_base_url_allows_tls_anywhere_and_plain_http_on_loopback() -> None:
    assert api_base("https://api.example.com/") == "https://api.example.com"
    assert api_base("http://[::1]:8000") == "http://[::1]:8000"


def test_requests_carry_the_trace_context_but_never_baggage(server: FakeServer) -> None:
    server.reply = lambda _: json_reply({"items": [], "rankers": ["keyword"]})
    with span("execute_tool search_images") as current:
        rest(server).search("roadmap", 3)
    [request] = server.received
    headers = {name.lower(): value for name, value in request.headers.items()}
    context = current.get_span_context()
    assert headers["traceparent"] == (
        f"00-{context.trace_id:032x}-{context.span_id:016x}-{context.trace_flags:02x}"
    )
    assert "baggage" not in headers
