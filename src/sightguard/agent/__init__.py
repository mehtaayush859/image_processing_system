"""The tool-calling agent (M7): a hand-written loop over the shared tool registry (ADR-0005).

The model proposes; the loop disposes. Every tool call the model asks for is untrusted output
(trust boundary TB3): it is checked against the registry, validated, budgeted, checked for
loops and, for side effects, confirmed by the user before anything runs.
"""
