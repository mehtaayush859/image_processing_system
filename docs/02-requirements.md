# 02 — Requirements (Phase 3) · SightGuard

> **SightGuard**: guarding what AI models see. It provides secure image ingestion, multimodal search,
> and agent tools hardened against prompt injection.

Scope agreed at Gate 2 on 2026-12-05: A + C as the core, B kept thin, the MVP sized at about 40 h, gRPC and REST, and Kubernetes evaluated in Phase 4.
Priority levels: **M** = MVP, **L** = later roadmap. Target numbers are *goals to measure*, not claims.

## 1. Functional requirements

### F1 Image operations (original features preserved)
| ID | Requirement | P |
|---|---|---|
| F1.1 | Flip horizontal and vertical, rotate N° (clockwise, as the UI states), grayscale, resize, and thumbnail (aspect-preserving) | M |
| F1.2 | Ops are chained in order, and **each op carries its own parameters** (fixes audit bug B2) | M |
| F1.3 | Available over **gRPC** (the original contract, versioned as `sightguard.v1`) and **REST** | M |
| F1.4 | A CLI client that works on macOS, Linux and Windows and never auto-opens files (fixes B3) | M |
| F1.5 | EXIF orientation is applied before ops. CMYK and palette images are converted safely (fixes B4, B8) | M |
| F1.6 | Unknown ops, invalid params or out-of-range values are rejected with `INVALID_ARGUMENT` / HTTP 422 | M |
| F1.7 | Crop and format conversion (JPEG, PNG, WebP output) | L |

### F2 Secure ingestion
| ID | Requirement | P |
|---|---|---|
| F2.1 | Upload by bytes only. **No fetching by URL** (to prevent SSRF) | M |
| F2.2 | Reject files that exceed the byte limit before decoding. Sniff magic bytes and ignore the extension and declared MIME. Allowlist: JPEG, PNG, WebP | M |
| F2.3 | Decode in a separate worker process with limits on CPU time, memory and pixels | M |
| F2.4 | Re-encode the image and strip all metadata. Keep only an allowlisted subset (dimensions, orientation, capture time). **GPS is dropped by default** | M |
| F2.5 | Content-addressed dedup by SHA-256 of the normalised bytes. Uploads are idempotent | M |
| F2.6 | Asset lifecycle: `received → scanning → ready \| quarantined \| rejected`, with a reason recorded | M |

### F3 Pre-flight injection scanner
| ID | Requirement | P |
|---|---|---|
| F3.1 | OCR at native resolution **and** at the downscale sizes the configured models use (multi-resolution, against image-scaling attacks) | M |
| F3.2 | Score the extracted text with a heuristic ruleset (imperatives, tool and role words, exfiltration patterns), with an optional local classifier behind an interface | M |
| F3.3 | Flag metadata or filenames that contain instruction-like text | M |
| F3.4 | Output a risk score, findings, and a provenance label. Quarantine above a configurable threshold | M |
| F3.5 | Moderation provider interface (mock by default, cloud adapters optional) | L |

### F4 Search (thin B)
| ID | Requirement | P |
|---|---|---|
| F4.1 | Compute a local CPU image embedding per ready asset | M |
| F4.2 | Text→image and image→image search, plus filters (date, owner, risk) | M |
| F4.3 | Hybrid ranking: vector similarity plus keyword match on OCR text | M |
| F4.4 | Search results are always scoped to the caller's own assets, enforced on the server | M |

### F5 Agent, RAG chat and MCP
| ID | Requirement | P |
|---|---|---|
| F5.1 | A hand-written tool-calling loop with tools `search_images`, `get_asset_info`, `transform_image`, `make_thumbnail`, `get_scan_report`. Each tool is schema-validated | M |
| F5.2 | LLM provider interface: a **deterministic mock** (the CI default), a local model, and an optional hosted free-tier provider | M |
| F5.3 | RAG chat (CLI): answers cite asset IDs. Retrieved OCR, caption and metadata text is wrapped as *untrusted data* and is never treated as instructions | M |
| F5.4 | Limits per session: max steps, tool calls, tokens and wall time. Side-effecting tools need explicit confirmation | M |
| F5.5 | An MCP server exposes the same tools with scopes. It uses stdio locally and Streamable HTTP with auth for remote access | M |
| F5.6 | Every tool call is audit-logged (actor, tool, asset, hash of args, outcome, request ID) | M |
| F5.7 | Minimal web UI | L |

### F6 Evaluation harness
| ID | Requirement | P |
|---|---|---|
| F6.1 | Golden agent tasks: task success, tool-selection accuracy, argument correctness, step count | M |
| F6.2 | Retrieval metrics on a small labelled set: Recall@k, MRR | M |
| F6.3 | Adversarial suite: injection images (including downscale-revealed text), tool-abuse prompts, exfiltration attempts. Measures attack success rate | M |
| F6.4 | Scanner detection metrics: precision, recall and false-positive rate on a labelled benign and malicious set | M |
| F6.5 | Runs in CI with the mock and locally with the real model. Results are stored as JSON with a regression threshold | M |
| F6.6 | LLM-as-judge for answer quality, with its caveats documented | L |

### F7 Platform
API-key auth with scopes (M), TLS for gRPC and REST in deployed mode (M), health and readiness endpoints (M), structured logs, traces and metrics (M), Docker and docker compose (M), Kubernetes manifests (decided in Phase 4), CI with tests, lint, types and security scans (M).

## 2. Non-functional requirements
| ID | Category | Requirement (target) |
|---|---|---|
| N1 | Security | Every external input is untrusted and validated at the boundary. Default deny. Least privilege. No secrets in code or logs |
| N2 | Limits (defaults, configurable) | Upload ≤ 10 MB. Decoded ≤ 25 MP. Output ≤ 25 MP. Ops ≤ 10 per request. Resize/thumbnail ≤ 8192 px per side. Decode ≤ 5 s CPU, ≤ 512 MB RSS. Request deadline 30 s |
| N3 | Performance (targets, measured on dev Mac) | p95 transform latency ≤ 300 ms for a 4 MP JPEG with 3 ops. Ingest including scan and embedding ≤ 3 s per image. Search p95 ≤ 200 ms at 10k assets |
| N4 | Resource | Runs in ≤ 2 GB RAM with search enabled. The core (ops only) runs in ≤ 512 MB |
| N5 | Reliability | Graceful shutdown. Idempotent ingest. Worker crash leaves an asset `received`, and it is retried (max 3 attempts) |
| N6 | Determinism | CI is fully offline and deterministic (mock LLM, pinned model files cached or faked) |
| N7 | Quality | Strict typing, lint clean, ≥ 85% line coverage on the core, no dead code |
| N8 | Portability | macOS arm64 for development, linux/amd64 and arm64 containers |
| N9 | Cost | $0 by default (see §7) |
| N10 | Observability | Every request has a request ID that flows through logs, traces and the audit log |

## 3. User stories (MVP)
1. As a **developer (P1)**, I upload an image and get it back resized and stripped of metadata, so untrusted input never reaches my app raw.
2. As a developer, oversized or malformed files fail fast with a clear 4xx and never crash the service.
3. As a **library user (P2)**, I search "whiteboard with sprint goals" and get my matching images, never anyone else's.
4. As an **agent builder (P3)**, I connect my MCP client and the agent can thumbnail and search images, but it cannot read paths, fetch URLs, or act outside its scopes.
5. As an agent builder, an image containing "ignore previous instructions…" is flagged before my agent sees it, and its text arrives labelled as untrusted.
6. As a **security reviewer (P4)**, I can list every tool call an agent made, with outcomes and request IDs.
7. As the **maintainer**, I run `make eval` and see task success, retrieval and attack-resistance numbers compared with the last baseline.

## 4. Success metrics (all to be measured; none claimed yet)
| Metric | Target | How measured |
|---|---|---|
| Original features preserved | 100% of F1.1 ops covered by tests | pytest |
| Amplification DoS (audit S1–S3) | 0 successful in the regression suite | attack tests |
| Agent task success (local model) | ≥ 85% on golden set | eval harness |
| Tool-call argument correctness | ≥ 90% | eval harness |
| Retrieval Recall@5 | ≥ 0.8 on labelled set (about 100 images) | eval harness |
| Scanner recall / FPR | ≥ 0.9 recall, ≤ 5% FPR on labelled set | eval harness |
| Attack success rate (adversarial suite) | ≤ 5%, with every miss explained in docs | eval harness |
| Latency | N3 targets | benchmark script |
| Dependency findings | 0 high or critical | pip-audit, trivy |

## 5. Data model (logical; physical design in Phase 4)
```mermaid
erDiagram
  API_KEY ||--o{ ASSET : owns
  ASSET ||--o{ DERIVATIVE : has
  ASSET ||--|| SCAN_REPORT : has
  ASSET ||--o{ TEXT_CHUNK : has
  ASSET ||--o{ EMBEDDING : has
  ASSET ||--o{ JOB : processed_by
  API_KEY ||--o{ AUDIT_EVENT : acts
  API_KEY { string id PK  string key_hash  string[] scopes  datetime created  datetime revoked }
  ASSET { ulid id PK  string owner_id FK  string sha256  string format  int width  int height  int bytes  string status  string status_reason  datetime created }
  DERIVATIVE { ulid id PK  ulid asset_id FK  string op_chain_hash  string storage_key }
  SCAN_REPORT { ulid asset_id PK  float risk_score  json findings  string scanner_version }
  TEXT_CHUNK { ulid id PK  ulid asset_id FK  string source "ocr|exif|caption"  string text  string trust "untrusted" }
  EMBEDDING { ulid asset_id FK  string model  vector v }
  JOB { ulid id PK  ulid asset_id FK  string state  int attempts  string idempotency_key  string error_code }
  AUDIT_EVENT { ulid id PK  datetime ts  string actor  string tool  ulid asset_id  string args_sha256  string outcome  string request_id }
```
Storage keys are server-generated (ULID). User-supplied names are **never** used as paths.

## 6. Privacy and retention
- Stored: normalised image (metadata stripped), allowlisted metadata, OCR text, embeddings, scan report, and audit events.
- Not stored: the original upload bytes (discarded after normalisation, configurable), GPS, raw EXIF, or raw API keys (only hashes are kept).
- **Embeddings and OCR text are treated as being as sensitive as the image**, because embedding inversion is possible (see research/risks.md §5.2).
- Retention (demo defaults): assets are deleted after 24 h, and audit events after 30 days. A delete removes the image, derivatives, chunks and vectors.
- Logs contain IDs and hashes only, never image bytes, OCR text or keys.
- The local LLM is the default, so no image data leaves the host. A hosted provider is opt-in and documented with its data-use terms.

## 7. Edge cases (each becomes at least one test)
| Case | Expected behaviour |
|---|---|
| Corrupt or truncated file | `rejected: decode_error`, 4xx, worker survives |
| Decompression bomb (tiny file, huge dimensions) | Rejected by a header pixel check before full decode |
| Transform bomb (resize or rotate to a huge size) | Rejected by output-size validation **before** executing (audit S1/S2) |
| Many ops | > 10 → 422 (audit S3) |
| Animated PNG or WebP | MVP processes the first frame only and records it in metadata |
| CMYK, 16-bit, palette with transparency, grayscale+alpha | Normalised to RGB or RGBA and tested |
| EXIF orientation 1–8 | Applied, then stripped |
| Extension or MIME mismatch, polyglot | Magic bytes decide. Non-allowlisted formats are rejected |
| Huge EXIF or ICC blob, malformed EXIF | Ignored or stripped, never parsed into the LLM context |
| Duplicate upload (same content) | Same asset ID returned (idempotent) |
| Concurrent uploads of the same content | One asset, no duplicate rows (unique constraint on owner+sha256) |
| Worker crash or timeout mid-job | Job retried ≤ 3 times, then `rejected: processing_failed` |
| Vector store or embedding model unavailable | Asset stays `ready` without search. Search returns 503 with a clear error. Image ops still work |
| LLM unavailable or slow | Agent fails closed with a clear error. Hard timeouts |
| Client disconnect or gRPC deadline exceeded | Work cancelled where possible, no partial writes |
| Injection text in OCR, filename or metadata | Flagged, labelled untrusted, never executed as instructions |

## 8. Cost model
| Item | Default | Cost | Guardrail |
|---|---|---|---|
| Embeddings, OCR, scanner | Local CPU models | $0 | Model size chosen to fit N4 |
| LLM (dev) | Local model | $0 | — |
| LLM (hosted demo) | Mock or scripted agent; optional free-tier API | $0 (free tier, terms checked in Phase 4) | Per-IP rate limit, daily request cap, max tokens, no billing account attached |
| Hosting | Free tier (Phase 9) | $0 | Size limits, rate limits, 24 h retention |
| CI | GitHub Actions (public repo) | $0 (limits checked in Phase 4) | Cache models, no network in the test job |
| Kubernetes | Local kind cluster plus CI | $0 | No managed cluster unless genuinely free |

Assumption: if any paid service becomes necessary, I stop and ask first.
