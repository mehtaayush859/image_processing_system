"""The provider port and its plain data types (no I/O here).

Tool calling (M7): the caller offers ``ToolSpec``s; the model may answer with ``ToolCall``s instead
of text. A tool call is a *request* from untrusted output, never a command: the agent validates,
budgets and (for side effects) confirms it before anything runs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool offered to the model: name, description and a JSON Schema for its arguments."""

    name: str
    description: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One call the model asked for. ``arguments`` is untrusted and not yet validated."""

    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Role
    content: str
    # An assistant turn that asked for tools; replayed in the history so the model sees it.
    tool_calls: tuple[ToolCall, ...] = ()
    # A tool turn: which tool produced ``content``.
    tool_name: str | None = None


@dataclass(frozen=True, slots=True)
class Completion:
    """The model's reply. ``text`` and ``tool_calls`` are untrusted: callers check both."""

    text: str
    prompt_tokens: int | None = None  # as reported by the provider, if it does
    output_tokens: int | None = None
    tool_calls: tuple[ToolCall, ...] = field(default=())


class LlmProvider(Protocol):
    @property
    def model(self) -> str: ...

    def complete(
        self, messages: list[ChatMessage], max_tokens: int, tools: Sequence[ToolSpec] = ()
    ) -> Completion:
        """One non-streaming chat completion, optionally offering ``tools``.

        Raises ``SightGuardError(UNAVAILABLE)`` when the model cannot answer (down, timed out,
        missing model, malformed reply): callers fail closed and never retry silently.
        """
        ...
