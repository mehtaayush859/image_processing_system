"""The provider port and its plain data types (no I/O here)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True, slots=True)
class Completion:
    """The model's reply. ``text`` is untrusted: callers sanitise it before anyone sees it."""

    text: str
    prompt_tokens: int | None = None  # as reported by the provider, if it does
    output_tokens: int | None = None


class LlmProvider(Protocol):
    @property
    def model(self) -> str: ...

    def complete(self, messages: list[ChatMessage], max_tokens: int) -> Completion:
        """One non-streaming chat completion.

        Raises ``SightGuardError(UNAVAILABLE)`` when the model cannot answer (down, timed out,
        missing model, malformed reply): callers fail closed and never retry silently.
        """
        ...
