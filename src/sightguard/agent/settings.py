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


class AgentWebSettings(AgentSettings):
    """The web agent (M12): the per-run budgets above, plus limits for the whole server.

    Read by the API as ``SIGHTGUARD_AGENT__*``; the agent runs only when a model is configured
    (``SIGHTGUARD_LLM__PROVIDER``) and ``enabled`` is true."""

    # Off keeps the agent closed while Ask uses the model (M15: small local models answer
    # questions well enough but complete few multi-step agent tasks).
    enabled: bool = True

    # Runs doing model or tool work at once, across all users; more are refused as busy.
    max_concurrent_runs: int = Field(default=2, ge=1, le=32)
    # How long an Approve / Deny card stays valid; the run then ends as expired.
    approval_seconds: float = Field(default=600.0, ge=10, le=3_600)
    # How long a finished run's answer and images stay in memory to be read (then gone).
    keep_seconds: float = Field(default=900.0, ge=60, le=86_400)
    # Images the tools made, per run (each one is also capped by the transform limits).
    max_output_bytes: int = Field(default=16 * 1024 * 1024, ge=1024 * 1024, le=256 * 1024 * 1024)
    max_runs_in_memory: int = Field(default=200, ge=1, le=10_000)
    runs_per_hour: int = Field(default=20, ge=1, le=1_000)  # per user


class AgentCliSettings(BaseSettings):
    """What ``sightguard agent`` reads from the environment. The agent talks to the model
    directly and to SightGuard only through the REST API with its own key."""

    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    llm: LlmSettings = Field(default_factory=LlmSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
