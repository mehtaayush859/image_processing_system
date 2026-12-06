# 01b — Vision, Options & Scope (Phase 2) — awaiting Gate 2

Inputs: `00-repo-audit.md` and `01-research.md`. Effort scale: S < 15 h, M 15–30 h, L 30–50 h, XL > 50 h.
Budget assumption: "2 weeks part-time" ≈ **30–40 focused hours**.

## 1. Three directions

### A. Secure image-operations agent platform (MCP-first)
- **Concept:** a hardened image-ops core exposed as gRPC/REST, an **MCP server**, and a transparent tool-calling agent. Security is the product: scopes, limits, audit log, no paths, no URL fetch.
- **Users:** P3 agent builders, P1 developers.
- **AI concepts:** tool calling, agents, MCP, evals (tool-call correctness), observability. RAG, vector DB and embeddings are not covered.
- **Depth / risk / effort:** high security depth, low technical risk, effort M.
- **Free hosting:** good. It's CPU-only and the agent can use a local LLM. The hosted demo can run without an LLM.

### B. Semantic image search with RAG
- **Concept:** multimodal embeddings (CLIP-family) + OCR + EXIF in a vector DB, with a RAG chatbot that answers questions about the library.
- **Users:** P2.
- **AI concepts:** embeddings, vector DB, multimodal, RAG, chatbot, retrieval metrics.
- **Depth / risk / effort:** medium depth. Competes directly with Immich. Effort M–L.
- **Free hosting:** weak. Embedding models need several hundred MB of RAM. Free-tier limits are to be verified in Phase 9.
- **Resume:** good for AI-engineer roles, weak for security roles.

### C. Secure ingestion pipeline with an AI security-analysis agent
- **Concept:** upload → validate → sandboxed decode → strip metadata → **pre-flight injection scan** (multi-resolution OCR plus heuristic and model classifier) → moderation via a provider interface → quarantine or accept, with an audit trail.
- **Users:** P1, P4.
- **AI concepts:** multimodal (OCR / vision), classification, agent-assisted triage, evals (detection precision and recall).
- **Depth / risk / effort:** high depth. Detection quality is a medium risk. Effort M.
- **Free hosting:** good.

## 2. Scores (1–5, weighted)

| Criterion (weight) | A | B | C | **A + C core + thin B** |
|---|---|---|---|---|
| Resume value for AI/agent security (30%) | 5 | 2 | 4 | **5** |
| Coverage of the target AI concepts (20%) | 3 | 4 | 2 | **5** |
| Fits 30–40 h (20%) | 4 | 3 | 4 | **2** |
| Free-hosting feasibility (15%) | 4 | 2 | 4 | **3** |
| Low delivery risk (15%) | 4 | 3 | 3 | **3** |
| **Weighted total** | **4.10** | 2.75 | 3.45 | **3.80** |

A alone scores highest. A + C + thin B costs some feasibility but is the only option that meets your definition of done, which requires RAG, vector DB, embeddings, chatbot and multimodal.

## 3. Recommendation: **A + C as the core, with B kept thin**

**Working name: "Pixelwarden"**, a secure image service whose tools AI agents can use safely. I have not checked whether the name is free on GitHub or PyPI.

The narrative is one coherent system, not ten buzzwords:
> Images come in through a hardened ingestion pipeline (C). Every image is turned into *untrusted, provenance-labelled* data: embeddings, OCR text and safe metadata go into a vector store (B, thin). An agent and an MCP server use least-privilege image tools and search over that data (A). An eval harness measures both how well tasks succeed and how well attacks are resisted.

Each concept has a real job here:
- Embeddings, vector DB and multimodal power search.
- RAG produces grounded answers about the library, with citations to asset IDs.
- The agent and MCP server perform operations.
- Observability and the eval harness prove that it works and stays safe.

**Honest warning:** your M0–M11 list, done properly, is roughly **70–90 hours**, not 30–40. Either accept about 4–5 part-time weeks, or cut to the MVP below. I recommend the MVP.

## 4. MVP (target ≈ 40 h)

1. **Hardened core.** Fix bugs B1–B8. Pure, typed image-ops library with limits (bytes, pixels, output size, op count, time). Format allowlist (JPEG, PNG, WebP). gRPC kept, REST gateway added (FastAPI). API-key auth. Proper error codes. Tests that reproduce S1–S3 first.
2. **Ingestion.** Sniff magic bytes, decode in a separate process with resource limits, strip EXIF (keeping a safe allowlisted subset), re-encode, store under opaque IDs. Storage: SQLite + local filesystem.
3. **Pre-flight injection scanner.** OCR at native size and at typical model downscale sizes. Heuristic plus optional small classifier. Produces a risk score and provenance labels.
4. **Search (thin B).** Local CLIP-family embeddings for image and text, OCR text, and an EXIF filter, in one vector store (choice made in Phase 4). Text→image and image→image search.
5. **Agent and MCP.** A hand-written tool-calling loop (no framework) over 5–6 tools: search, describe, transform, thumbnail, get_metadata, plus a scan report. The MCP server exposes the same tools with scopes. The LLM sits behind a provider interface: a **deterministic mock** for CI and a local model for real runs (Ollama-style; to be verified in Phase 4).
6. **RAG chat (CLI first).** Answers questions grounded in retrieved assets, cites IDs, and treats retrieved text as data.
7. **Eval harness.** Golden tasks (tool-call correctness, task success), retrieval metrics (Recall@k, MRR on a small labelled set), and an **adversarial suite** (injection images, tool-abuse prompts). Runs in CI with the mock and locally with the real model.
8. **Observability.** Structured JSON logs with request IDs, OpenTelemetry traces for the agent loop and tools, and basic metrics.
9. **Security.** Threat model, attack tests, pip-audit, a secrets scan, container scan and SBOM in CI.
10. **Ship.** Docker image, README, demo deployment of the safe subset (decided in Phase 9).

## 5. Later roadmap (post-MVP)
Async job queue with retries and idempotency keys, Postgres + pgvector or Qdrant at scale, a minimal web UI, cloud-vision adapters (free tiers), captioning model, multi-tenant with row-level filtering, LLM-as-judge evals, a fuzzing campaign on the decode path (Atheris), and signed request URLs.

## 6. Deliberately NOT building
- **URL fetching**, to avoid SSRF. Uploads only, and this is documented as a design decision.
- **SVG, PDF, EPS, TIFF and GIF animation support**, to keep the parser attack surface small.
- CDN or delivery optimisation, competing with Immich on UX, video, model training or fine-tuning.
- Kubernetes or microservices sprawl. One service plus a worker process is enough.
- Agent frameworks (LangChain, CrewAI, etc.) by default. Any framework would need its own ADR.
- Paid APIs as a requirement.

## 7. Decisions needed from you at Gate 2
1. Direction: **A + C core + thin B** (recommended), or A only, B only, or C only.
2. Scope: **MVP at about 40 h** (recommended), or the full M0–M11 at about 70–90 h.
3. Name: "Pixelwarden" or your own.
4. Keep gRPC alongside REST? Recommended: yes. It preserves the original work, and REST serves the demo and UI.
