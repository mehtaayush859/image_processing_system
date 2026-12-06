# PROGRESS

**Current phase:** 7 — **M0 Foundation done**, waiting for user "continue" → M1. Gate 5 passed 2026-12-06 (K8s in MVP).
Gates 0 and 2 passed 2026-12-05.
**Branches:** `milestone/m0-foundation` pushed to origin 2026-12-06 (= local `feat/m0-foundation` + handoff). `main` untouched.

## Environment (2026-12-05)
- macOS, Python 3.14.7, git 2.54, Docker present. Not installed: `gh`, `uv`, `pip-audit` (global).
- Project venv `.venv/` (gitignored) holds uv 0.13.13; deps locked in `uv.lock`.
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

## M0 evidence (2026-12-06)
- 21 passed + 3 strict xfail (B1, B2, B4), coverage 95%; ruff + mypy --strict clean; pip-audit clean.
- gitleaks: no leaks (history + tree). Trivy image: 0 fixable HIGH/CRITICAL after OS upgrade + pip removal.
- Container smoke test passed (non-root uid 10001, read-only rootfs, caps dropped).
- CI triggers on PRs and main only: open a PR from `milestone/m0-foundation` to run it.

## Next step
M1 hardened core service (see 05-milestones.md) on `feat/m1-hardened-core`.
