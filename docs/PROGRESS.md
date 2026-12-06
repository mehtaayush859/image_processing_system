# PROGRESS

**Current phase:** 2 — complete, waiting at **Gate 2** (user picks direction/scope in `docs/01b-vision-and-scope.md` §7).
Gate 0 passed 2026-12-05.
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

- D3: Phase 1 research done by 3 sub-agents → `docs/research/*.md`; lead spot-checked key claims (see 01-research.md).
- D4 (proposed, pending Gate 2): A + C core + thin B, MVP ≈ 40 h, working name "Pixelwarden".

## Next step
After Gate 2 decision: Phase 3 requirements → `docs/02-requirements.md`, then Phase 4 architecture, Phase 5 threat model → Gate 5.
