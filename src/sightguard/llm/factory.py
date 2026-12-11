"""The configured provider, or None when the operator has not enabled one."""

from __future__ import annotations

from sightguard.llm.ollama import OllamaProvider
from sightguard.llm.provider import LlmProvider
from sightguard.llm.settings import LlmSettings


def build_provider(settings: LlmSettings) -> LlmProvider | None:
    """No network call here: an unreachable model shows up per request as ``unavailable``,
    so the API still starts (and serves everything else) while Ollama is down."""
    if settings.provider == "ollama":
        return OllamaProvider(settings)
    return None
