"""Install the OpenTelemetry SDK with an OTLP/gRPC exporter (extra ``otel``).

Imported only by ``tracing.configure_tracing``, so processes without the extra never load it.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from sightguard.telemetry.settings import TelemetrySettings


def install(settings: TelemetrySettings, service: str, version: str) -> None:
    """Make this process export its spans. Spans are batched off the request path; the SDK
    flushes the batch when the process exits."""
    endpoint = settings.otlp_endpoint
    if endpoint is None:
        raise ValueError("an OTLP endpoint is required")
    exporter = OTLPSpanExporter(
        endpoint=endpoint,
        insecure=urlsplit(endpoint).scheme == "http",  # settings allow http on loopback only
        timeout=settings.export_timeout_seconds,
    )
    provider = TracerProvider(
        resource=Resource.create({"service.name": service, "service.version": version}),
        sampler=ParentBased(TraceIdRatioBased(settings.sample_ratio)),
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
