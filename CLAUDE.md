# CLAUDE.md

Image Processing System → being rebuilt into a secure, AI-powered image service (portfolio project).
Owner: Ayush (SWE → security engineering, AI/agent security focus).

## Resume here
Read `docs/PROGRESS.md` first: current phase, decisions, next step. Findings live in `docs/`.

## Workflow rules
- Phased with gates; stop at each gate and wait for "continue". Phases 0–5: write only under `docs/`.
- Research before code. Cite official sources with dates; mark unverified claims. No fabricated metrics.
- Per milestone: concept card → tests first → implement → lint/type/test → self-review → security check
  → update docs + PROGRESS.md → small conventional commit on a feature branch.
- Ask before any push, publish, deploy, global install, or touching files outside this folder.
- No force-push, no history rewrite, no destructive commands.
- Secrets only in env vars; keep `.env.example` current.

## Engineering bar
- Strict typing, lint + format, high-value tests, no dead code, no broad `except`.
- Pin every dependency and justify it; no known high/critical vulns.
- AI layer behind a provider interface; default local/mock so CI is deterministic and offline.

## Token discipline
- Short chat replies (~15 lines) pointing to docs. Don't read binaries (e.g. `Sample_image1.jpg`).
- Sub-agents only for independent research/review, ≤3, writing summaries to `docs/`.

## Current code (pre-rebuild)
- `server.py` gRPC :50051, `client.py` CLI, `image_processor.proto`; stubs are generated/committed.
