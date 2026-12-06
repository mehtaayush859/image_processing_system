# ADR-0001: Python 3.14 + uv toolchain

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
We need a modern, reproducible Python toolchain. The dev Mac already runs 3.14.7.

## Decision
Python 3.14, uv with a committed `uv.lock` (hashes), ruff (including the bandit-derived `S` rules), mypy --strict, pytest with hypothesis and pytest-cov, and pre-commit.

## Alternatives considered
3.12/3.13 work but are older for no benefit. 3.15 has no onnxruntime wheels (research/platform-stack.md). Poetry and pip-tools are slower and give weaker lock ergonomics. pyright is a fine alternative to mypy, and mypy was chosen for familiarity in interviews.

## Consequences
Every key dependency has 3.14 wheels (verified on PyPI 2026-12-05: onnxruntime, grpcio universal2, Pillow, psycopg-binary). If a later dependency lacks 3.14 wheels, we fall back to 3.13 with a new ADR.
