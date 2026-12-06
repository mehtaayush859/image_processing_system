# ADR-0008: OpenTelemetry + structlog + Prometheus

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
We need to debug agent runs and pipelines and show observability skills, vendor-neutral and free.

## Decision
The OTel SDK with gRPC and FastAPI instrumentation plus manual spans for the sandbox, scanner stages, embedding and agent steps. It exports OTLP to a Collector, which feeds Jaeger (traces) and Prometheus (metrics), viewed in Grafana via docker compose. structlog writes JSON logs with the trace ID. A redaction test ensures no image bytes, OCR text or secrets are logged.

## Alternatives considered
Hosted SaaS (Grafana Cloud Free is optional later). Langfuse or Phoenix for LLM tracing (consider post-MVP).

## Consequences
Compose gains about 4 services in dev only. They are not required for CI or the demo.
