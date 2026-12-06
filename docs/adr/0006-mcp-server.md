# ADR-0006: MCP server using the official SDK, as an API client

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
Agent builders want image tools over MCP, and the MCP security guidance warns about token passthrough and confused deputies.

## Decision
Official `mcp` 2.3.0 SDK (spec 2026-07-28). Tools are defined once in `sightguard.tools`. The server calls the REST API with its own least-privilege key and holds no DB credentials. It runs over stdio locally and over Streamable HTTP with bearer auth (audience-validated) remotely. Tool descriptions are static, versioned and hash-pinned in tests to detect drift.

## Alternatives considered
Calling the services in-process (more privilege, two authz paths). FastMCP third-party wrappers (extra dependency).

## Consequences
One authorization chokepoint. Slight latency from the extra HTTP hop is acceptable.
