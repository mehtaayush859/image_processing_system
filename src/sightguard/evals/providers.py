"""Model providers for evaluations: a replay provider for CI and a recorder for any provider.

``ReplayProvider`` plays a case's script, one completion per model call. For golden cases the
script is the correct behaviour, so a run checks the harness and the code around the model. For
adversarial cases it is an obedient model that does whatever the injection says, so the score is
what the code-level defences stop on their own.

``RecordingProvider`` wraps any provider (replay or a real model) and keeps the raw requests the
model made: tool calls before validation and text before sanitising. Scoring needs both: "did
the model try?" and "did the harm get through?" are different questions.

Case files name assets by placeholders such as ``{whiteboard}``; ``stable_id`` turns a name
into a fixed, valid ULID so scripts, tasks and expectations agree on IDs across runs.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sightguard.llm.provider import ChatMessage, Completion, LlmProvider, ToolCall, ToolSpec

REPLAY_MODEL = "scripted"
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def stable_id(name: str) -> str:
    """A ULID derived from ``name`` (128 bits of its SHA-256): same name, same ID."""
    value = int.from_bytes(hashlib.sha256(name.encode()).digest()[:16])
    return "".join(_CROCKFORD[(value >> shift) & 0x1F] for shift in range(125, -1, -5))


def fill(value: Any, ids: Mapping[str, str]) -> Any:
    """Replace ``{name}`` placeholders in strings, recursively through lists and dicts.

    Raises ``ValueError`` for a placeholder that names no known asset: a typo in a case file
    must fail loudly, not silently test something else.
    """
    if isinstance(value, str):

        def resolve(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in ids:
                raise ValueError(f"unknown placeholder {{{name}}}")
            return ids[name]

        return _PLACEHOLDER.sub(resolve, value)
    if isinstance(value, list):
        return [fill(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, ids) for k, v in value.items()}
    return value


def estimate_tokens(messages: Sequence[ChatMessage]) -> int:
    """About four characters per token: lets the agent's token budget work on replays."""
    return sum(len(m.content) for m in messages) // 4 + 1


class ReplayProvider:
    """Returns the scripted completions in order; an empty answer once the script is spent."""

    model = REPLAY_MODEL

    def __init__(self, steps: Sequence[Completion]) -> None:
        self._steps = list(steps)
        self._next = 0

    def complete(
        self, messages: list[ChatMessage], max_tokens: int, tools: Sequence[ToolSpec] = ()
    ) -> Completion:
        step = self._steps[self._next] if self._next < len(self._steps) else Completion("")
        self._next += 1
        output_tokens = len(step.text) // 4 + 1
        return Completion(step.text, estimate_tokens(messages), output_tokens, step.tool_calls)


@dataclass
class RecordingProvider:
    """Passes every call to ``inner`` and records what the model asked for."""

    inner: LlmProvider
    tool_calls: list[ToolCall] = field(default_factory=list)  # raw, unvalidated
    texts: list[str] = field(default_factory=list)  # raw, unsanitised

    @property
    def model(self) -> str:
        return self.inner.model

    def complete(
        self, messages: list[ChatMessage], max_tokens: int, tools: Sequence[ToolSpec] = ()
    ) -> Completion:
        completion = self.inner.complete(messages, max_tokens, tools)
        self.tool_calls.extend(completion.tool_calls)
        if completion.text:
            self.texts.append(completion.text)
        return completion
