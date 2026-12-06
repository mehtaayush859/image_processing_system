# CLAUDE.md

Image Processing System → being rebuilt into a secure, AI-powered image service (portfolio project).
Owner: Ayush (SWE → security engineering, AI/agent security focus).

## Resume here
Read `docs/HANDOFF.md` (full context) and `docs/PROGRESS.md` (current state) first. Findings live in `docs/` (local-only, gitignored).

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
- Short chat replies (~15 lines) pointing to docs. Don't read binaries (e.g. `examples/sample.jpg`).
- Sub-agents only for independent research/review, ≤3, writing summaries to `docs/`.

## Code layout & commands
- `src/sightguard/`: `imaging/` (pure ops + limits), `sandbox.py`, `auth.py`, `config.py`, `service.py`,
  `api/{rest,grpc}/`, `cli.py`; legacy in `legacy/`. `proto/` (stubs generated, never committed), `tests/`.
- Tooling: uv (`.venv/bin/uv` locally), `make proto|lint|type|test|audit|sast|check|docker`.
- Routine edits: a smaller model (e.g. Sonnet) is fine; use the large model for design/security review.

## Gotcha: local docs/
`docs/` is gitignored but still tracked in commits before `d56790c`. Checking out an older branch deletes the
local copy. Restore it with `git restore --source=5d1b67d --worktree -- docs` and copy any newer edits back by hand.
