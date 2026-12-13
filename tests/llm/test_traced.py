"""The traced provider: one span and the LLM metrics per call, never prompt or reply text."""

from __future__ import annotations

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from prometheus_client import REGISTRY

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.provider import ChatMessage, Role, ToolSpec
from sightguard.llm.traced import TracedProvider
from tests.llm.scripted import ScriptedProvider
from tests.spans import named

PRIVATE = "the-users-private-question"
PROMPT = [ChatMessage(Role.USER, PRIVATE)]
TOOL = ToolSpec("search_images", "Search.", {"type": "object"})


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_a_call_is_a_span_with_usage_and_is_counted(spans: InMemorySpanExporter) -> None:
    before_ok = sample("sightguard_llm_requests_total", provider="test-a", outcome="ok")
    before_in = sample("sightguard_llm_tokens_total", provider="test-a", kind="input")
    provider = TracedProvider(ScriptedProvider(reply=lambda _: f"echo {PRIVATE}"), "test-a")
    provider.complete(PROMPT, 64, [TOOL])
    chat = named(spans.get_finished_spans(), "chat scripted")
    assert chat.attributes == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "test-a",
        "gen_ai.request.model": "scripted",
        "gen_ai.request.max_tokens": 64,
        "sightguard.llm.messages": 1,
        "sightguard.llm.tools_offered": 1,
        "sightguard.llm.tool_calls": 0,
        "gen_ai.usage.input_tokens": 100,
        "gen_ai.usage.output_tokens": 10,
    }
    assert PRIVATE not in chat.to_json()
    assert sample("sightguard_llm_requests_total", provider="test-a", outcome="ok") == (
        before_ok + 1
    )
    assert sample("sightguard_llm_tokens_total", provider="test-a", kind="input") == (
        before_in + 100
    )


def test_a_failed_call_is_an_error_span_counted_by_code(spans: InMemorySpanExporter) -> None:
    before = sample("sightguard_llm_requests_total", provider="test-b", outcome="unavailable")
    provider = TracedProvider(ScriptedProvider(fail=True), "test-b")
    with pytest.raises(SightGuardError) as exc:
        provider.complete(PROMPT, 64)
    assert exc.value.code is ErrorCode.UNAVAILABLE
    chat = named(spans.get_finished_spans(), "chat scripted")
    assert chat.status.status_code is StatusCode.ERROR
    assert chat.attributes is not None
    assert chat.attributes["sightguard.error_code"] == "unavailable"
    assert sample("sightguard_llm_requests_total", provider="test-b", outcome="unavailable") == (
        before + 1
    )
