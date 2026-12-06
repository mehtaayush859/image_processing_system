# PROGRESS

**Current phase:** 0 — complete, waiting at **Gate 0** (user reviews `docs/00-repo-audit.md`).
**Branch:** `docs/phase-0-audit` (from `main` @ `02d43d4`). Nothing pushed.

## Environment (2026-12-05)
- macOS, Python 3.14.7, git 2.54, Docker present. Not installed: `gh`, `uv`, `pip-audit` (global).
- Audit venv lived in the session scratchpad (outside repo); repo has no deps file yet.
- Network: PyPI reachable. GitHub auth for push: not checked (push needs user approval anyway).

## Decisions
- D1: Repo was already cloned in this folder; worked in place.
- D2: Phase 0–5 docs committed on `docs/phase-0-audit`.

## Key findings (details in 00-repo-audit.md)
- Client broken on macOS (`os.startfile`); rotate direction inverted; one `rotate_degrees` shared by all ops.
- Resize/rotate/op-count amplification DoS; no auth, plaintext, binds all interfaces; accepts 43 formats.

## Next step
On "continue": Phase 1 market research → `docs/01-research.md` (may use ≤3 research sub-agents).
