"""One call per process entry point to turn on what ``TelemetrySettings`` asks for."""

from __future__ import annotations

from sightguard.logs import log_event
from sightguard.telemetry.metrics import serve_metrics
from sightguard.telemetry.settings import TelemetrySettings
from sightguard.telemetry.tracing import configure_tracing


def start_telemetry(settings: TelemetrySettings, service: str, *, metrics: bool = True) -> None:
    """Export spans as ``service`` and, for long-running servers (``metrics``), serve /metrics.

    Raises ``TelemetryConfigError`` when export is configured but impossible: better to refuse
    to start than to run blind while the operator believes traces are collected.
    """
    tracing = configure_tracing(settings, service)
    serving = metrics and serve_metrics(settings)
    log_event("telemetry_started", service=service, tracing=tracing, metrics=serving)
