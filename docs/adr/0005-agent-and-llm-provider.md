# ADR-0005: Hand-written agent loop behind an LLM provider port

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
The agent must be transparent, testable offline and free. The user wants to understand the concepts deeply.

## Decision
About 200 lines of loop code with typed tools, budgets, confirmation for side effects and untrusted-data wrapping. An `LlmProvider` protocol has three implementations: `ScriptedProvider` (deterministic, CI), `OllamaProvider` (qwen3:4b for dev), and `GroqProvider` (optional demo, opt-in, data terms re-verified before use).

## Alternatives considered
LangGraph, the OpenAI Agents SDK, PydanticAI and CrewAI: faster to start, but they hide the loop, add dependencies and are harder to explain. We may revisit after the MVP with a comparison.

## Consequences
More code to own. In exchange we get full control of the security checks and clear interview explanations. Small local models make tool-calling mistakes, which the eval harness quantifies.
