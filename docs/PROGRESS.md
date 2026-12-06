# PROGRESS

**Current phase:** 5 — complete, waiting at **Gate 5** (approve `03-architecture.md`, `adr/`, `04-threat-model.md`, K8s-in-MVP).
Gates 0 and 2 passed 2026-12-05.
**Branch:** `docs/phase-0-audit` (from `main` @ `02d43d4`). Nothing pushed.

## Environment (2026-12-05)
- macOS, Python 3.14.7, git 2.54, Docker present. Not installed: `gh`, `uv`, `pip-audit` (global).
- Audit venv lived in the session scratchpad (outside repo); repo has no deps file yet.
- Network: PyPI reachable. GitHub auth for push: not checked (push needs user approval anyway).

## Decisions
- D1: Repo was already cloned in this folder; worked in place.
- D2: Phase 0–5 docs committed on `docs/phase-0-audit`.
- D3: Phase 1 research done by 3 sub-agents → `docs/research/*.md`; lead spot-checked key claims (see 01-research.md).
- D4 (Gate 2): A + C core + thin B; MVP ≈ 40 h; gRPC + REST; more AI concepts added post-MVP.
- D5: Name **SightGuard** (repo/package `sightguard`; free on PyPI 2026-12-05).
- D6: Kubernetes = kind + Kustomize CI job (ADR-0009), +6–8 h → MVP ≈ 48 h; pending Gate 5.
- D7 (proposed): Python 3.14, Postgres+pgvector (+FTS, Procrastinate), ONNX models (CLIP B-32, RapidOCR, deberta classifier), hand-written agent, official MCP SDK — see 03-architecture.md.

## Key findings (details in 00-repo-audit.md)
- Client broken on macOS (`os.startfile`); rotate direction inverted; one `rotate_degrees` shared by all ops.
- Resize/rotate/op-count amplification DoS; no auth, plaintext, binds all interfaces; accepts 43 formats.

## Next step
After Gate 5: Phase 6 → `docs/05-milestones.md` (proposed milestone plan), then M0 on a new `feat/m0-foundation` branch.
