"""A provider wrapper that traces and counts every model call (M9).

Attributes follow the OpenTelemetry GenAI conventions, limited to what is safe to export:
operation, provider, model, token budget and usage, and counts. Never the prompt, the
completion or tool arguments: they hold user and image text (SR-40).
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.provider import ChatMessage, Completion, LlmProvider, ToolSpec
from sightguard.telemetry.metrics import LLM_REQUESTS, LLM_SECONDS, LLM_TOKENS
from sightguard.telemetry.tracing import Attributes, span


class TracedProvider:
    """Delegates to ``inner``; adds a ``chat <model>`` span and the ``sightguard_llm_*`` metrics."""

    def __init__(self, inner: LlmProvider, provider_name: str) -> None:
        self._inner = inner
        self._name = provider_name  # an operator-chosen constant ("ollama"): a safe label

    @property
    def model(self) -> str:
        return self._inner.model

    def complete(
        self, messages: list[ChatMessage], max_tokens: int, tools: Sequence[ToolSpec] = ()
    ) -> Completion:
        attributes: Attributes = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": self._name,
            "gen_ai.request.model": self.model,
            "gen_ai.request.max_tokens": max_tokens,
            "sightguard.llm.messages": len(messages),
            "sightguard.llm.tools_offered": len(tools),
        }
        started = time.perf_counter()
        outcome = ErrorCode.INTERNAL.value  # anything but a SightGuardError is a bug
        with span(f"chat {self.model}", attributes) as current:
            try:
                completion = self._inner.complete(messages, max_tokens, tools)
            except SightGuardError as err:
                outcome = err.code.value
                raise
            else:
                outcome = "ok"
            finally:
                LLM_SECONDS.labels(self._name).observe(time.perf_counter() - started)
                LLM_REQUESTS.labels(self._name, outcome).inc()
            current.set_attribute("sightguard.llm.tool_calls", len(completion.tool_calls))
            for kind, tokens in (
                ("input", completion.prompt_tokens),
                ("output", completion.output_tokens),
            ):
                if tokens is not None:
                    current.set_attribute(f"gen_ai.usage.{kind}_tokens", tokens)
                    LLM_TOKENS.labels(self._name, kind).inc(tokens)
        return completion
