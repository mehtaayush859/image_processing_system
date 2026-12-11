"""Agent tools (M7), defined once and shared by the agent loop and the MCP server (ADR-0006).

Each tool takes asset IDs and small typed arguments only, never paths or URLs (SR-25), and calls
the REST API with the caller's own scoped key, so scopes, the owner filter, rate limits and the
audit log apply exactly as for any other client. Tool results are untrusted data.
"""
