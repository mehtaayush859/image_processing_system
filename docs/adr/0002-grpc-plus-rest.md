# ADR-0002: Keep gRPC, add REST, share one core

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
The original project is gRPC. Browsers, the demo and most agent tooling expect HTTP/JSON. The user wants both.

## Decision
A single image with two entrypoints: grpcio server (`sightguard.v1`) and FastAPI. Both call the same typed core services and the same auth layer. The new proto uses a per-op `oneof` with explicit params, which fixes B2. buf handles lint and breaking-change checks, and stubs are generated at build time.

## Alternatives considered
grpc-gateway (a Go sidecar, extra language and process). Connect-python (less mature in Python, unverified). REST only (throws away the original work and the gRPC skill).

## Consequences
Two transports to test. This is mitigated by thin adapters and a shared contract test suite that runs the same cases over both.
