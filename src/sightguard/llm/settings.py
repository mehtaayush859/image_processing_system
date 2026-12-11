"""LLM configuration (``SIGHTGUARD_LLM__*``), read by the API process."""

from __future__ import annotations

from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, PositiveInt, model_validator

from sightguard.netutil import is_loopback


class LlmSettings(BaseModel):
    model_config = {"frozen": True}

    # "none": /v1/ask answers 503 unavailable. "ollama": a local Ollama server (dev default).
    provider: Literal["none", "ollama"] = "none"
    base_url: str = "http://127.0.0.1:11434"
    model: str = Field(default="qwen3:4b", min_length=1, max_length=100)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)  # socket timeout: bounds generation
    max_output_tokens: int = Field(default=512, ge=16, le=4096)  # Ollama num_predict
    context_tokens: int = Field(default=8192, ge=1024, le=131_072)  # Ollama num_ctx
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)  # 0: repeatable answers
    seed: PositiveInt = 42

    @model_validator(mode="after")
    def _plaintext_only_on_loopback(self) -> Self:
        """Prompts carry the user's image text: off this host they must travel over TLS."""
        parts = urlsplit(self.base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("llm.base_url must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("llm.base_url must not carry credentials, a query or a fragment")
        if parts.scheme == "http" and not is_loopback(parts.hostname):
            raise ValueError("llm.base_url must use https unless the host is loopback")
        return self
