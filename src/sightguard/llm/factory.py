"""The configured provider, or None when the operator has not enabled one."""

from __future__ import annotations

from sightguard.llm.ollama import OllamaProvider
from sightguard.llm.provider import LlmProvider
from sightguard.llm.settings import LlmSettings
from sightguard.llm.traced import TracedProvider


def build_provider(settings: LlmSettings) -> LlmProvider | None:
    """No network call here: an unreachable model shows up per request as ``unavailable``,
    so the API still starts (and serves everything else) while Ollama is down. Every call is
    traced and counted (M9)."""
    if settings.provider == "ollama":
        return TracedProvider(OllamaProvider(settings), "ollama")
    return None
