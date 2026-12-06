# 05 — Milestone Plan (Phase 6) · SightGuard

Gate 5 was approved on 2026-12-06 with Kubernetes in the MVP. Every milestone follows the same loop: concept card → tests first → implement → lint, type and test →
self-review → security checks → docs and PROGRESS → commit on `feat/<milestone>`. I stop for your "continue" after each one.
**Honest total: about 52 h** (40 h core + Kubernetes 6–8 h + a buffer for the async pipeline and scanner).

| M | Name | Est. | Resume skill shown |
|---|---|---|---|
| M0 | Foundation | 5 h | Python packaging, CI/CD, supply-chain hygiene, Docker |
| M1 | Hardened core service (gRPC v1 + REST) | 7 h | Secure API design, DoS hardening, sandboxing, authn/z |
| M2 | Storage, metadata and audit | 4 h | Postgres schema design, tenant isolation, audit logging |
| M3 | Async ingestion pipeline | 4 h | Job queues, idempotency, failure handling |
| M4 | Pre-flight injection scanner | 4 h | Multimodal AI (OCR), AI-security detection engineering |
| M5 | Embeddings and vector search | 4 h | Embeddings, vector DB (pgvector), hybrid search |
| M6 | RAG and chat CLI | 3 h | RAG, grounded answers, chatbot |
| M7 | Agent with tool calling, plus MCP server | 6 h | AI agents, tool calling, MCP, least privilege |
| M8 | Evaluation harness | 4 h | Agent evals, retrieval metrics, regression testing |
| M9 | Observability | 2 h | OpenTelemetry, structured logging, metrics |
| M10 | Kubernetes (kind + Kustomize) | 6 h | Kubernetes, Pod Security, NetworkPolicy, IaC scanning |
| M11 | Adversarial and security testing | 3 h | Red-teaming LLM apps, attack regression suites |
| M12 | Docs, release, hosting | — (Phases 8–9) | Technical writing, release engineering |

---

### M0 Foundation
- **Scope:**
  - Move the code into a `src/sightguard` package (`git mv` keeps history).
  - Add `pyproject.toml` with uv and `uv.lock`, plus ruff, mypy --strict and pytest.
  - Generate protobuf stubs at build time and remove the committed stubs.
  - Write characterization tests for the original ops.
  - Add `.gitignore`, `.env.example`, pre-commit, GitHub Actions CI (lint, type, test, pip-audit, gitleaks) with SHA-pinned actions, and a non-root Dockerfile.
- **Concept card:** characterization tests and reproducible builds.
- **Tests first:** one test per original op through the real gRPC server. Known bugs B1 and B2 are captured as strict `xfail` tests, so fixing them in M1 flips them to passing.
- **Security:** pip-audit clean, gitleaks clean, and the container runs as non-root.
- **Done when:** `make check` passes locally, the CI workflow is valid, the container builds and serves, and the original features are covered by tests.

### M1 Hardened core service
- **Scope:**
  - New `sightguard.v1` proto with a per-op `oneof`.
  - Pure `imaging` module with op-chain simulation and limits.
  - Sandboxed child process.
  - REST (FastAPI) and gRPC on the same core, both with API-key auth and scopes.
  - Proper error codes, deadlines, localhost bind and an explicit message size.
  - A new cross-platform CLI. Fix B1–B8.
- **Concept card:** defence in depth for untrusted file parsing (validation, then sandbox, then limits).
- **Tests first:** AB1–AB4, AB6, AB8 and AB15 attack tests, the authz matrix, hypothesis tests on op chains, and a contract test suite that runs the same cases over REST and gRPC.
- **Security:** Semgrep CE added to CI. The audit's DoS reproductions now fail.
- **Done when:** every audit S-finding that applies to the core is fixed and covered by a regression test.

### M2 Storage, metadata and audit
- **Scope:** Postgres + pgvector via compose, migrations, `assets`, `api_keys` and `audit_events` tables, a repository layer that always applies the owner filter, a blob store, and the assets CRUD API.
- **Concept card:** multi-tenant isolation and IDOR.
- **Tests first:** two-tenant tests (AB7), the delete cascade, and an append-only audit role.
- **Done when:** integration tests pass against real Postgres in CI.

### M3 Async ingestion pipeline
- **Scope:** Procrastinate jobs (received → normalised → scanned → indexed), idempotent ingest keyed on owner + sha256, retries with a cap, and metadata stripping with the allowlist.
- **Concept card:** idempotency and at-least-once delivery.
- **Tests first:** duplicate and concurrent uploads, worker crash and retry, EXIF/GPS stripping, CMYK, animated images.

### M4 Pre-flight injection scanner
- **Scope:**
  - RapidOCR at native resolution and at the model downscale sizes.
  - A rules engine, plus the ONNX deberta classifier behind a `Classifier` port.
  - Risk score and quarantine.
  - A fixture generator for attack images (plain, low-contrast, tiny font, downscale-revealed, metadata).
- **Concept card:** multimodal prompt injection and the image-scaling attack.
- **Tests first:** AB9–AB11 fixtures, with expected detections.
- **Security:** model files pinned by SHA-256 (SR-51).

### M5 Embeddings and vector search
- **Scope:** CLIP B-32 ONNX embedder (fastembed), pgvector HNSW, text→image and image→image search, FTS on OCR text, RRF fusion, and filters.
- **Concept card:** embeddings and vector search.
- **Tests first:** owner-filter tests, a fake-embedder ranking test, and measured RAM.

### M6 RAG and chat CLI
- **Scope:** retrieve → build a context with `<untrusted_data>` wrapping → generate with the LLM provider port (Scripted, Ollama) → answers that cite asset IDs → plain-text CLI chat.
- **Concept card:** RAG and how it fails.
- **Tests first:** citation validity, no URL rendering (AB12), and the scripted provider.

### M7 Agent with tool calling, plus MCP server
- **Scope:**
  - A hand-written loop and tool registry that agent and MCP share.
  - Budgets, loop detection and confirmation for side effects.
  - An MCP server (stdio, then Streamable HTTP with bearer auth), using its own scoped key.
- **Concept cards:** tool calling and agents, then MCP.
- **Tests first:** budget and scope enforcement, the tool-manifest snapshot (AB14), AB13, and the authz matrix over MCP.

### M8 Evaluation harness
- **Scope:** four suites (golden tasks, retrieval, scanner, adversarial), JSON reports, a baseline, and a CI regression gate.
- **Concept card:** evaluating agents and RAG.
- **Deliverable:** the first *real* numbers from Ollama on your Mac, recorded with the model and hardware.

### M9 Observability
- **Scope:** OTel traces (API, sandbox, scanner, agent steps), structlog JSON, Prometheus metrics, and the Jaeger/Grafana compose stack.
- **Concept card:** the three pillars and trace propagation.
- **Tests:** a redaction test (SR-40).

### M10 Kubernetes
- **Scope:** Kustomize base and overlays, Pod Security `restricted`, default-deny NetworkPolicy, probes, limits, a kind e2e job in CI, and `trivy config`.
- **Concept card:** the Kubernetes security model.
- **Done when:** CI deploys to kind, the smoke tests pass, and a blocked connection is proven.

### M11 Adversarial and security testing
- Full AB1–AB17 run, the load/timeout test, and re-verification of ATLAS and OWASP IDs.
- Every finding is fixed and given a regression test, and the residual-risk list is updated.

### M12 Release and hosting
These are Phases 8–9 in the brief: final audit, SBOM, README, LICENSE, SECURITY.md, demo hosting (ask first) and resume bullets.
