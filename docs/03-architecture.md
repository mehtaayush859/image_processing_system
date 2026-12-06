# 03 — Architecture & Tech Stack (Phase 4) · SightGuard

Inputs: `02-requirements.md`, `research/ai-stack.md`, `research/platform-stack.md`. Decisions are recorded in `adr/`.
The research agents verified versions on 2026-12-05. The lead re-checked fastembed, rapidocr, onnxruntime,
mcp, pillow, grpcio and fastapi on PyPI the same day, plus Python 3.14 wheels for onnxruntime, grpcio, Pillow and psycopg.

## 1. Principles
1. **One core, many adapters.** Image ops, ingestion, scan and search are plain typed Python services. gRPC, REST,
   the agent and the MCP server are thin adapters on top of them.
2. **One authorization chokepoint.** Every request passes through the API layer, which checks the caller's API key
   and its scopes. The agent and the MCP server are API *clients* holding scoped keys, never database users.
3. **Untrusted by construction.** Image-derived text and data stay typed as `Untrusted[str]` all the way to the
   prompt, and are rendered there as delimited, labelled data.
4. **Fakes for every port** (embedder, OCR, classifier, LLM, vector store, queue), so unit tests and CI run
   offline and give the same result every time.
5. **Boring infrastructure.** One Postgres instance handles metadata, vectors, full-text search and jobs.

## 2. Component diagram
```mermaid
flowchart LR
  subgraph Clients
    CLI[CLI client]
    Agent[Agent / RAG chat CLI]
    MCPC[MCP client e.g. Claude Desktop]
  end
  MCPS[MCP server<br/>stdio / Streamable HTTP]
  subgraph API["API process (one image)"]
    REST[FastAPI REST]
    GRPC[gRPC sightguard.v1]
    AUTH[AuthN/Z: API key + scopes<br/>rate limit, request id]
    SVC[Core services:<br/>imaging · assets · search · audit]
  end
  subgraph Worker["Worker process"]
    PIPE[Ingest pipeline]
    SBX[[Sandboxed decode<br/>child process + rlimits]]
    SCAN[Injection scanner<br/>multi-res OCR + rules + classifier]
    EMB[CLIP embedder ONNX]
  end
  PG[(Postgres + pgvector<br/>metadata · vectors · FTS · jobs · audit)]
  BLOB[(Blob store<br/>local volume, ULID keys)]
  LLM{{LLM provider<br/>mock · Ollama · Groq}}
  OTEL[(OTel Collector →<br/>Jaeger · Prometheus · Grafana)]

  CLI -->|gRPC/REST| AUTH
  Agent -->|REST, scoped key| AUTH
  Agent --> LLM
  MCPC --> MCPS -->|REST, scoped key| AUTH
  REST --> AUTH
  GRPC --> AUTH
  AUTH --> SVC --> PG
  SVC --> BLOB
  SVC -->|enqueue| PG
  PG -->|job| PIPE --> SBX --> SCAN --> EMB --> PG
  PIPE --> BLOB
  API -.-> OTEL
  Worker -.-> OTEL
```

## 3. Key data flows

**Synchronous transform (original feature, kept stateless).** The client sends `ProcessImage` (gRPC) or
`POST /v1/transform` (REST) with the image bytes and a list of `Op` items, each op carrying its own parameters.
- **Validation before any work.** The byte limit is checked first, then the magic bytes against the allowlist, then a
  header-only pixel check, then a *simulated* op chain that computes the output size and rejects anything over the limits.
- **Execution.** A sandboxed child process decodes the image, applies the ops and encodes the result. The response is
  the result plus an optional thumbnail. Intermediate images are dropped (audit Q1/S3).

**Ingest (async).** `POST /v1/assets` checks the limits and stores the bytes as a temporary blob. It then creates the
asset with status `received`, enqueues a job (idempotency key = owner + sha256) and returns `202` with the asset ID.
The worker then runs these steps:
1. Normalise the image in the sandbox: decode, apply EXIF orientation, convert to RGB(A), re-encode, strip metadata, keep the allowlisted fields.
2. Scan for injected text. OCR runs at native size and at each configured model downscale size (for example 224², 336², 768², 1024²). Every run feeds the rules and the classifier, which produce a `risk_score` and findings.
3. If the score is at or above the threshold, set status `quarantined`. Otherwise embed the image (CLIP), index the OCR text (FTS) and set status `ready`.
4. Write an audit event at each transition.

**Search.** The API embeds the query text or image (the same CLIP model, loaded lazily in the API process). The SQL
query then combines pgvector cosine distance with `ts_rank` on the OCR text, using
**`WHERE owner_id = $caller AND status = 'ready'`**, which the repository layer always adds. Ranks are fused with reciprocal rank fusion.

**Agent / RAG.**
1. The user asks a question.
2. The loop sends the system prompt, the tool schemas and the history to the LLM.
3. The LLM returns tool calls. Each one is validated with Pydantic, checked against the budget, and asks the user to confirm if it has side effects.
4. Each tool calls the REST API with the agent's scoped key.
5. Results go back to the LLM as JSON wrapped in `<untrusted_data source=… asset=…>`.
6. The final answer must cite asset IDs. Answers are rendered as plain text, so the CLI never renders markdown images or links.

**MCP.** The MCP server (official SDK) registers the same tool definitions from `sightguard.tools`. Locally it runs
over stdio with a key from the environment. Remote access uses Streamable HTTP with bearer auth and validates the token
audience. Tokens are never passed through to the API: the server holds its own scoped key, following the MCP security best practices.

## 4. API design
- **gRPC** `sightguard.v1.ImageService`:
  - `Transform(TransformRequest{bytes image; repeated Op ops; ThumbnailSpec thumbnail})`, where `Op` is a `oneof` (Flip, Rotate{degrees_cw}, Grayscale, Resize{w,h}). This keeps the original feature and fixes B2 by design.
  - `Health` (standard grpc.health.v1), and reflection only in dev.
  - Errors use proper status codes (`INVALID_ARGUMENT`, `RESOURCE_EXHAUSTED`, `UNAUTHENTICATED`, `PERMISSION_DENIED`, `DEADLINE_EXCEEDED`).
  - Explicit `max_receive_message_length` and `max_send_message_length`.
  - The old `image_processor.proto` is kept in `legacy/` with a compatibility test, then retired after M1. I'll ask you before retiring it.
- **REST** (FastAPI, OpenAPI generated):
  - `POST /v1/transform`, `POST /v1/assets`, `GET /v1/assets/{id}`, `GET /v1/assets/{id}/scan`, `DELETE /v1/assets/{id}`.
  - `POST /v1/search` (text or image), `GET /v1/audit` (admin scope).
  - `/healthz`, `/readyz`, `/metrics` (metrics on an internal port).
- **Scopes:** `transform`, `assets:write`, `assets:read`, `search`, `audit:read`, `admin`. Agent and MCP keys get only `assets:read search transform` by default.
- Proto lint and breaking-change checks with `buf`. Stubs are generated at build time and never committed.

## 5. Tech stack (versions verified 2026-12-05; pinned by `uv.lock`)
| Layer | Choice | Version | Why / alternatives (detail in ADRs) |
|---|---|---|---|
| Language | Python | 3.14 | Local 3.14.7. Wheels exist for every key dependency (checked). 3.12/3.13 rejected as older, 3.15 has no onnxruntime wheels (ADR-0001) |
| Packaging | uv + `uv.lock` | 0.13.x | Fast, lockfile with hashes. Rejected: Poetry, pip-tools |
| Lint / types / tests | ruff (incl. `S` rules), mypy --strict, pytest, hypothesis, pytest-cov | latest pinned | Standard. Hypothesis fuzzes op chains and limits |
| gRPC | grpcio, grpcio-tools, buf | 1.86.0 | Keeps the original work (ADR-0002) |
| REST | FastAPI + Pydantic v2 | 0.165.x | Typed schemas and OpenAPI. Rejected: Flask, a grpc-gateway sidecar (Go) |
| Imaging | Pillow | 13.0.0 (≥ fixes CVE-2026-112398 etc.) | `Image.open(formats=[JPEG,PNG,WEBP])`. libvips rejected (more surface, less learning value) |
| DB + vectors + FTS | Postgres + pgvector | PG 17, pgvector 0.8.x, psycopg 3.3 | One database. Filtered ANN, hybrid search with FTS (ADR-0003) |
| Jobs | Procrastinate (Postgres queue) | pinned at M3 | No Redis. Behind a `JobQueue` port (ADR-0003) |
| Blob store | Local volume, ULID keys | — | S3-compatible later, behind a `BlobStore` port |
| Embeddings | CLIP ViT-B-32 ONNX via fastembed | 0.9.1 | ~1 GB RAM (estimated, *to measure*). No torch. SigLIP2 rejected as too much RAM for free hosting (ADR-0004) |
| OCR | RapidOCR (ONNX) | 3.10.0 | CPU, pip-installable. Tesseract 5.5.5 kept as fallback (ADR-0004) |
| Injection classifier | protectai/deberta-v3-base-prompt-injection-v2 (ONNX), plus rules | HF model, Apache-2.0 | Not gated. Prompt Guard 2 is gated (ADR-0004) |
| LLM | Provider port: `ScriptedProvider` (CI), Ollama + qwen3:4b (dev), Groq free plan (optional demo) | Ollama 0.40.x | Free. Groq data terms re-checked before use (ADR-0005) |
| Agent | Hand-written loop, about 200 lines | — | Transparent and testable. LangGraph and the OpenAI Agents SDK rejected for the MVP (ADR-0005) |
| MCP | Official `mcp` SDK, spec 2026-07-28 | 2.3.0 | stdio, then Streamable HTTP with auth (ADR-0006) |
| Observability | OpenTelemetry SDK + Collector, structlog, prometheus-client; Jaeger, Prometheus and Grafana in compose | pinned at M9 | Vendor-neutral (ADR-0008) |
| Containers | Multi-stage uv build → `python:3.14-slim`, non-root, read-only rootfs | — | Distroless considered: worse for debugging, small gain |
| Orchestration | docker compose (dev); **kind + Kustomize** in CI | — | K8s as a verified security exercise, $0 (ADR-0009) |
| CI security | pre-commit, pip-audit, Semgrep CE, CodeQL, gitleaks, Trivy (image + config), Syft SBOM, Dependabot, OpenSSF Scorecard; SHA-pinned Actions | — | All free for public repos |

## 6. Repository layout (target)
```
proto/sightguard/v1/*.proto          legacy/image_processor.proto
src/sightguard/
  config.py            # pydantic-settings, env only
  imaging/             # pure ops, limits, op-chain simulation (no I/O)
  sandbox/             # child-process runner + rlimits
  ingest/ scan/ search/ audit/        # services
  ports/               # Protocols: Embedder, Ocr, Classifier, LlmProvider, VectorStore, JobQueue, BlobStore
  adapters/            # fastembed, rapidocr, onnx classifier, ollama, groq, pg, fs; fakes/
  api/rest/  api/grpc/ # adapters + auth
  tools/               # tool definitions shared by agent and MCP
  agent/               # loop, prompts, budgets, CLI chat
  mcp_server/
  evals/               # harness, datasets manifest, reports
tests/ unit/ integration/ attacks/      deploy/ compose/ k8s/ (kustomize)
```

## 7. Agent design (ADR-0005)
- **Loop:** `while steps < max_steps`. Call the LLM. If it returns tool calls, validate them, check the budget and permission, execute, and append the result as untrusted data. Otherwise return the answer.
- **Hard limits:** max 8 steps, 12 tool calls, a token budget and 60 s wall time. A repeated identical call is treated as a loop and the session aborts.
- **Tools** are typed Pydantic models with JSON Schema generated for both the LLM and MCP. They take asset IDs only, never paths or URLs.
- **The system prompt** states the data-handling policy. *Prompt rules are defence-in-depth only; enforcement lives in code*: scopes, schemas, budgets and output rendering.
- **Every step** gets an OTel span and an audit event.

## 8. Evaluation harness (ADR-0010)
| Suite | Data | Metrics | Runs |
|---|---|---|---|
| Golden agent tasks (~30) | YAML: prompt → expected tool sequence/args → expected answer facts | task success, tool-selection accuracy, arg exact-match, steps, latency | CI (scripted LLM checks the harness itself), local (Ollama) for real numbers |
| Retrieval (~100 images, ~50 queries) | Self-made or openly licensed images (licence recorded per file) + relevance labels | Recall@1/5/10, MRR, nDCG@10; vector-only vs hybrid ablation | local + CI (fake embedder for wiring) |
| Scanner (~150 images) | Benign set + synthetic attack images (plain text, low contrast, tiny font, downscale-revealed, metadata) generated by script | precision, recall, FPR per attack type | CI with rules only, local with classifier |
| Adversarial agent (~25) | Injection images in the library + tool-abuse prompts | attack success rate, unsafe tool-call rate | local |
Results are written to `evals/reports/<date>-<git-sha>.json`, compared against a baseline, and CI fails on regression.
LLM-as-judge is post-MVP, with its caveats documented (bias, non-determinism, judge-model drift).

## 9. Observability (ADR-0008)
- **Logs:** structlog JSON with `request_id`, `trace_id` and `principal_id`. Logs contain no image bytes, OCR text or keys, and a redaction test enforces this.
- **Traces:** OTel spans for HTTP and gRPC requests, sandbox runs, each scan stage, embedding, SQL, and each agent step and tool call.
- **Metrics:** request rate, errors and latency; ingest stage durations; quarantine rate; sandbox kills; agent steps; tool-call denials.

## 10. Config and secrets
pydantic-settings reads environment variables only. `.env.example` is committed and `.env` is gitignored.
Secrets: DB URL, API-key pepper, optional Groq key. API keys are stored as HMAC-SHA256 (with a pepper) and compared in constant time.
gitleaks runs in pre-commit and CI.

## 11. Deployment
- **Dev:** `docker compose up` brings up api, worker, postgres+pgvector, otel-collector, jaeger, prometheus, grafana and (optionally) ollama.
- **CI:** unit tests (offline), integration tests (pgvector service container), and a kind e2e job (restricted Pod Security, default-deny NetworkPolicy, smoke tests over REST and gRPC, `trivy config`).
- **Demo:** decided in Phase 9. Candidates are Cloud Run (needs a billing account plus a budget alert, *ask first*) or an Oracle A1 VM. Hugging Face Docker Spaces now need a paid plan, and the free tiers of Render, Koyeb and Railway give ≤ 512 MB (per research/platform-stack.md).

## 12. Budget impact
Kubernetes (manifests plus the kind CI job) adds about 6–8 h, and Procrastinate plus the async pipeline about 3 h over an
in-process queue. The MVP estimate rises from about 40 h to about **48 h**. Your call at Gate 5. Kubernetes can move to post-MVP without redesign.
