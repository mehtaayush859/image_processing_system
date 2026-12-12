"""Request context, settings, span helpers, stage replay and log correlation."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import ValidationError

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid
from sightguard.logs import REDACTED, JsonFormatter, log_event
from sightguard.telemetry import tracing
from sightguard.telemetry.context import current_request_id, request_scope
from sightguard.telemetry.metrics import serve_metrics
from sightguard.telemetry.settings import TelemetrySettings
from sightguard.telemetry.stages import Stage, StageClock
from sightguard.telemetry.tracing import (
    TRACEPARENT_RE,
    configure_tracing,
    current_traceparent,
    inject_headers,
    links_to,
    mark_error,
    replay_stages,
    server_span,
    span,
)
from tests.spans import named

CALLER_TRACE = "0af7651916cd43dd8448eb211c80319c"
CALLER = f"00-{CALLER_TRACE}-b7ad6b7169203331-01"


@pytest.fixture
def json_log() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("sightguard")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)


def _records(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


# --- request context -------------------------------------------------------------------------


def test_request_scope_sets_and_restores_a_fresh_ulid() -> None:
    assert current_request_id() is None
    with request_scope() as outer:
        assert is_ulid(outer)
        assert current_request_id() == outer
        with request_scope() as inner:
            assert inner != outer
            assert current_request_id() == inner
        assert current_request_id() == outer
    assert current_request_id() is None


def test_request_scope_reenters_a_stored_id_but_refuses_garbage() -> None:
    with request_scope("01JF0000000000000000000000") as rid:
        assert rid == "01JF0000000000000000000000"
    with pytest.raises(ValueError, match="ULID"), request_scope("x\n{forged}"):
        pass


# --- settings --------------------------------------------------------------------------------


def test_settings_default_to_no_export() -> None:
    settings = TelemetrySettings()
    assert settings.otlp_endpoint is None
    assert settings.metrics_port is None
    assert settings.trust_incoming_context is False
    assert configure_tracing(settings, "test") is False
    assert serve_metrics(settings) is False


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://collector.example:4317",  # plaintext off loopback
        "ftp://127.0.0.1:4317",
        "http://user:pw@127.0.0.1:4317",
        "http://127.0.0.1:4317?x=1",
        "127.0.0.1:4317",
    ],
)
def test_unsafe_endpoints_are_refused(endpoint: str) -> None:
    with pytest.raises(ValidationError):
        TelemetrySettings(otlp_endpoint=endpoint)


@pytest.mark.parametrize("endpoint", ["http://127.0.0.1:4317", "https://otel.example:4317"])
def test_safe_endpoints_are_accepted(endpoint: str) -> None:
    assert TelemetrySettings(otlp_endpoint=endpoint).otlp_endpoint == endpoint


def test_missing_extra_is_a_startup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Export asked for but impossible: refuse to start rather than run blind."""
    monkeypatch.setitem(__import__("sys").modules, "sightguard.telemetry.export", None)
    with pytest.raises(tracing.TelemetryConfigError, match="otel"):
        configure_tracing(TelemetrySettings(otlp_endpoint="http://127.0.0.1:4317"), "test")


# --- spans -----------------------------------------------------------------------------------


def test_untrusted_traceparent_becomes_a_link_not_the_parent(
    spans: InMemorySpanExporter,
) -> None:
    with server_span("GET /x", {"traceparent": CALLER}, trust_incoming=False, attributes={}):
        pass
    server = named(spans.get_finished_spans(), "GET /x")
    assert server.kind is SpanKind.SERVER
    assert server.parent is None
    assert format(server.context.trace_id, "032x") != CALLER_TRACE
    assert [format(link.context.trace_id, "032x") for link in server.links] == [CALLER_TRACE]


def test_trusted_traceparent_is_the_parent(spans: InMemorySpanExporter) -> None:
    with server_span("GET /x", {"traceparent": CALLER}, trust_incoming=True, attributes={}):
        pass
    server = named(spans.get_finished_spans(), "GET /x")
    assert server.parent is not None
    assert format(server.context.trace_id, "032x") == CALLER_TRACE
    assert not server.links


def test_server_span_ignores_malformed_and_unrelated_headers(spans: InMemorySpanExporter) -> None:
    carrier = {"traceparent": "garbage", "baggage": "user=secret"}
    with server_span("GET /x", carrier, trust_incoming=True, attributes={}):
        pass
    server = named(spans.get_finished_spans(), "GET /x")
    assert server.parent is None
    assert not server.links


def test_server_span_is_a_root_even_inside_another_span(spans: InMemorySpanExporter) -> None:
    with span("outer"), server_span("GET /x", {}, trust_incoming=False, attributes={}):
        pass
    assert named(spans.get_finished_spans(), "GET /x").parent is None


def test_errors_carry_a_code_never_the_exception_text(spans: InMemorySpanExporter) -> None:
    def fail() -> None:
        with span("work") as current:
            mark_error(current, "not_found")
            raise RuntimeError("secret image text")

    with pytest.raises(RuntimeError):
        fail()
    work = named(spans.get_finished_spans(), "work")
    assert work.status.status_code is StatusCode.ERROR
    assert work.attributes is not None
    assert work.attributes["sightguard.error_code"] == "not_found"  # the first code wins
    assert work.status.description == "not_found"
    assert work.attributes["error.type"] == "RuntimeError"
    assert not work.events  # no recorded exception, so no message or stack trace
    assert "secret" not in str(work.to_json())


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        (SightGuardError(ErrorCode.CORRUPT_IMAGE, "secret image text"), "corrupt_image"),
        (ValueError("secret image text"), "internal"),
    ],
)
def test_an_escaping_exception_leaves_its_code_and_type_not_its_message(
    spans: InMemorySpanExporter, raised: Exception, code: str
) -> None:
    def fail() -> None:
        with span("outer"), span("work"):
            raise raised

    with pytest.raises(type(raised)):
        fail()
    for name in ("work", "outer"):  # every span the exception leaves
        current = named(spans.get_finished_spans(), name)
        assert current.status.status_code is StatusCode.ERROR
        assert current.status.description == code
        assert current.attributes is not None
        assert current.attributes["sightguard.error_code"] == code
        assert current.attributes["error.type"] == type(raised).__qualname__
        assert not current.events
        assert "secret" not in current.to_json()


def test_traceparent_round_trip_for_the_queue(spans: InMemorySpanExporter) -> None:
    assert current_traceparent() is None  # no active span: nothing to store
    with span("upload") as upload:
        stored = current_traceparent()
        assert stored is not None
        assert TRACEPARENT_RE.fullmatch(stored)
        assert set(inject_headers()) == {"traceparent"}
    (link,) = links_to(stored)
    assert link.context.span_id == upload.get_span_context().span_id
    assert links_to(None) == ()
    assert links_to("00-zz") == ()


def test_replayed_stages_nest_by_time_and_keep_their_times(spans: InMemorySpanExporter) -> None:
    stages = [
        Stage("scan.ocr.native", 110, 150),
        Stage("scan.ocr.224:nearest", 150, 190),
        Stage("scan", 100, 200),
        Stage("decode", 50, 100),
        Stage("normalize", 200, 260),
    ]
    with span("sandbox.run"):
        replay_stages(stages)
    finished = spans.get_finished_spans()
    parent = named(finished, "sandbox.run")
    scan = named(finished, "ingest.scan")
    assert (scan.start_time, scan.end_time) == (100, 200)
    for name in ("ingest.decode", "ingest.scan", "ingest.normalize"):
        assert named(finished, name).parent.span_id == parent.context.span_id  # type: ignore[union-attr]
    for name in ("ingest.scan.ocr.native", "ingest.scan.ocr.224:nearest"):
        assert named(finished, name).parent.span_id == scan.context.span_id  # type: ignore[union-attr]


def test_stage_clock_records_even_when_the_stage_fails() -> None:
    clock = StageClock()
    with clock.stage("decode"):
        pass
    with pytest.raises(ValueError, match="bad"), clock.stage("scan"):
        raise ValueError("bad")
    names = [s.name for s in clock.stages]
    assert names == ["decode", "scan"]
    assert all(s.end_ns >= s.start_ns for s in clock.stages)


# --- logs ------------------------------------------------------------------------------------


def test_log_lines_carry_request_and_trace_ids(json_log: io.StringIO) -> None:
    with request_scope() as rid, span("work") as current:
        log_event("inside")
    log_event("outside")
    inside, outside = _records(json_log)
    context = current.get_span_context()
    assert inside["request_id"] == rid
    assert inside["trace_id"] == format(context.trace_id, "032x")
    assert inside["span_id"] == format(context.span_id, "016x")
    assert "request_id" not in outside
    assert "trace_id" not in outside


def test_secret_like_fields_are_redacted(json_log: io.StringIO) -> None:
    log_event(
        "oops",
        authorization="Bearer sg_x",
        api_key="sg_y",
        db_password="pw",  # noqa: S106  (fake value: the test is that it is redacted)
        token="t",  # noqa: S106
        prompt_tokens=12,
        key_id="kid",
    )
    (record,) = _records(json_log)
    for field in ("authorization", "api_key", "db_password", "token"):
        assert record[field] == REDACTED
    assert record["prompt_tokens"] == 12  # counts of tokens are not secrets
    assert record["key_id"] == "kid"


def test_no_valid_span_means_no_trace_fields(json_log: io.StringIO) -> None:
    with trace.use_span(trace.INVALID_SPAN):
        log_event("x")
    assert "trace_id" not in _records(json_log)[0]
