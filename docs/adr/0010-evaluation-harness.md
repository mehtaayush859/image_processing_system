# ADR-0010: Own evaluation harness with deterministic CI mode

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
Resume claims must be backed by measured numbers, and agent quality and attack resistance must be regression-tested.

## Decision
A pytest-style harness in `sightguard.evals` with four suites (golden tasks, retrieval, scanner, adversarial). Datasets are versioned with a licence per file. Reports are JSON keyed by git SHA, compared with a baseline, and CI fails on regression. CI runs the scripted provider to test the harness itself. Real numbers come from local runs and are recorded with the model, version and hardware.

## Alternatives considered
promptfoo, DeepEval or Inspect: good tools, but they would hide the learning. They can be compared post-MVP.

## Consequences
Numbers from small local models on a small dataset are reported with sample sizes and never overstated.
