"""A deterministic LLM for tests: replies are computed from the prompt, and prompts are recorded.

Recording is the point: security tests assert on exactly what the model was shown (which
assets, whether hostile text arrived escaped inside its untrusted block).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.provider import ChatMessage, Completion

SCRIPTED_MODEL = "scripted"
_SOURCE_ID = re.compile(r'<untrusted_data source="ocr" asset="([^"]+)">')


def source_ids(messages: list[ChatMessage]) -> list[str]:
    """The asset IDs of the untrusted blocks in the prompt, in order."""
    return _SOURCE_ID.findall(messages[-1].content)


def cite_first(messages: list[ChatMessage]) -> str:
    """A well-behaved model: one grounded sentence citing the first source."""
    ids = source_ids(messages)
    return f"The answer is in [{ids[0]}]." if ids else "NO_ANSWER"


@dataclass
class ScriptedProvider:
    reply: Callable[[list[ChatMessage]], str] = cite_first
    fail: bool = False  # behave like an unreachable model
    prompts: list[list[ChatMessage]] = field(default_factory=list)
    model: str = SCRIPTED_MODEL

    def complete(self, messages: list[ChatMessage], max_tokens: int) -> Completion:
        self.prompts.append(messages)
        if self.fail:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "the language model is unavailable")
        return Completion(
            self.reply(messages), prompt_tokens=100, output_tokens=min(10, max_tokens)
        )
