"""Agent and agent-CLI configuration (``SIGHTGUARD_AGENT__*``, ``SIGHTGUARD_LLM__*``)."""

from __future__ import annotations

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.llm.settings import LlmSettings
from sightguard.telemetry.settings import TelemetrySettings


class AgentSettings(BaseModel):
    """Hard per-session budgets (SR-27, OWASP LLM10). Each stops the session when reached."""

    model_config = {"frozen": True}

    max_steps: int = Field(default=8, ge=1, le=50)  # model calls
    max_tool_calls: int = Field(default=12, ge=1, le=100)
    # prompt + output tokens summed over the session, as the provider reports them. Each step
    # resends the history, so this grows faster than the visible conversation.
    max_tokens: int = Field(default=40_000, ge=1_000, le=1_000_000)
    # Checked before every model and tool call; one call can overrun it by its own timeout.
    wall_seconds: float = Field(default=120.0, gt=0, le=3_600)


class AgentCliSettings(BaseSettings):
    """What ``sightguard agent`` reads from the environment. The agent talks to the model
    directly and to SightGuard only through the REST API with its own key."""

    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    llm: LlmSettings = Field(default_factory=LlmSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
