# AI stack research: SightGuard (embeddings, vector store, OCR, LLM, MCP, injection classifiers)

Researched 2026-12-05. Constraints: Python 3.12/3.13, CPU-only, free, Mac arm64 dev, free-tier host with
512 MB–2 GB RAM, deterministic offline CI.
Versions and dates come from the PyPI JSON API (`https://pypi.org/pypi/<pkg>/json`), the GitHub releases API,
or Hugging Face model API (`https://huggingface.co/api/models/<id>`), all accessed 2026-12-05.
File sizes are the largest weight file in the HF repo (fp32 unless noted). **UNVERIFIED** means I did not
confirm it against an official source today.

Wheel note: "py3 wheel" means a pure-Python `py3-none-any` wheel, so it works on 3.12/3.13 and arm64 as long as its
native dependencies do. "abi3" means one compiled wheel covers all CPython versions at or above its floor.

---

## 1. Image–text embedding models (CPU)

| Option | Latest runtime version (date) | Model / weights | License | 3.12/3.13 + mac arm64 |
|---|---|---|---|---|
| OpenCLIP ViT-B-32 (`laion2b_s34b_b79k`) via `open-clip-torch` | open-clip-torch 4.2.2 (2026-11-10), MIT | 605 MB safetensors, 512-d | MIT (model tag) | py3 wheel; needs torch 2.15.0 (2026-10-28), cp312/cp313 macOS arm64 wheels (~139 MB) |
| CLIP ViT-B-32 ONNX via `fastembed` (`Qdrant/clip-ViT-B-32-vision` + `-text`) | fastembed 0.9.1 (2026-10-24), Apache-2.0 | vision.onnx 352 MB + text.onnx 254 MB (fastembed lists 0.34 + 0.25 GB), 512-d | MIT | py3 wheel; onnxruntime 1.32.0 (2026-11-13) has cp312/cp313 macOS 14 arm64 wheels (22.5 MB); requires Python >=3.11 |
| Immich's ONNX exports (e.g. `immich-app/ViT-B-32__openai`) loaded directly with onnxruntime | onnxruntime 1.32.0 | visual 352 MB + textual 254 MB fp32; fp16/ARM NN variants exist | No license tag on the HF repo (**UNVERIFIED**; the upstream OpenAI CLIP is MIT) | same as above |
| Apple MobileCLIP (`apple/MobileCLIP-S2-OpenCLIP`, `apple/MobileCLIP2-S0`) via open_clip | open-clip-torch 4.2.2 | S2: 398 MB; MobileCLIP2-S0: 300 MB `.pt` | `apple-amlr` (custom Apple license; commercial use **UNVERIFIED**, likely restricted) | torch path only, no official ONNX export found |
| SigLIP / SigLIP2 base (`google/siglip2-base-patch16-224`, `timm/ViT-B-16-SigLIP2`) via transformers or open_clip | transformers 5.26.0 (2026-12-04), sentence-transformers 6.3.0 (2026-11-11) | SigLIP2 base: 1.50 GB; SigLIP base: 813 MB | Apache-2.0 | torch path; no first-party ONNX found (**UNVERIFIED** community exports) |

RAM: Immich's model table gives these estimates (fp32, CPU, no acceleration, image decoding not included):
ViT-B-32__laion2b-s34b-b79k ≈ 1001 MiB, ViT-B-16-SigLIP2__webli ≈ 3038 MiB,
ViT-SO400M-16-SigLIP2-384 ≈ 3854 MiB.
Source: https://docs.immich.app/features/searching/ (accessed 2026-12-05). The page says only that "the default search model is fast" and does not name it. The commonly cited default, ViT-B-32__openai, is **UNVERIFIED**.

Pros/cons for SightGuard:
- **fastembed / ONNX CLIP B-32**: no torch (a large saving in image size and RAM), deterministic CPU inference,
  and Qdrant maintains it. Con: CLIP B-32 recall is low next to SigLIP2, and fastembed's image list is short
  (resnet50, CLIP B-32, Unicom B-32/B-16): https://qdrant.github.io/fastembed/examples/Supported_Models/ (accessed 2026-12-05).
- **open_clip + torch**: the most model choice and good learning value. Con: torch alone is several hundred MB
  installed and is a poor fit for a 512 MB–1 GB host.
- **SigLIP2**: better retrieval, but ≈3 GB RAM by Immich's estimate, so it is out for free tier.
- **MobileCLIP**: small and fast, but its license is unclear for a public demo.

**Recommendation:** CLIP ViT-B-32 as ONNX (fastembed or plain onnxruntime with the Qdrant/Immich exports), 512-d.
Put it behind an `Embedder` interface. CI uses a deterministic hash-based mock embedder, and the real model is an
optional extra with a pinned SHA of the model files. Revisit SigLIP2 only if the host has 4 GB or more.

---

## 2. Vector stores

| Option | Latest (date) | License | Mode | Metadata filtering | 3.12/3.13, mac arm64 |
|---|---|---|---|---|---|
| pgvector + Postgres | extension v0.8.7 (latest tag, GitHub); `pgvector` Python 0.5.1 (2026-10-09) | PostgreSQL license (**UNVERIFIED**, not re-read today); Python pkg MIT | server (Postgres 13+) | full SQL `WHERE`; iterative index scans since 0.8.0 fix filtered-ANN underfill | py3 wheel; Docker images for PG 15–19 |
| Qdrant | server v1.20.3 (2026-12-01); `qdrant-client` 1.20.0 (2026-10-22) | Apache-2.0 | server, or client local mode `QdrantClient(":memory:")` / `path=` | rich payload filters, payload indexes | py3 wheel |
| Chroma | chromadb 1.5.9 (2026-05-05) | Apache-2.0 | embedded or server | `where` metadata filters | cp39-abi3 wheel, macOS arm64 |
| LanceDB | lancedb 0.42.1 (2026-11-30) | Apache-2.0 | embedded (file-based) | SQL-like filters | cp311-abi3 wheel, macOS arm64 (80.7 MB); Python >=3.11 |
| FAISS | faiss-cpu 1.16.1 (2026-12-04) | MIT | library only | none built in (you manage IDs and metadata yourself) | cp312/cp313 macOS arm64 wheels |
| sqlite-vec | 0.1.9 (2026-03-31) | MIT or Apache-2.0 | embedded SQLite extension | metadata, auxiliary and partition-key columns | wheels incl. macOS arm64; README warns it is "pre-v1, expect breaking changes" |

pgvector index limits: HNSW and IVFFlat both index `vector` up to 2,000 dimensions (`halfvec` up to 4,000). `hnsw.max_scan_tuples` defaults to 20,000.
https://github.com/pgvector/pgvector (accessed 2026-12-05).
Qdrant local mode is documented as "useful for development, prototyping and testing" and CI:
https://github.com/qdrant/qdrant-client (accessed 2026-12-05). sqlite-vec: https://github.com/asg017/sqlite-vec (accessed 2026-12-05).

Free hosting (official pricing pages, accessed 2026-12-05):
- **Qdrant Cloud Free:** 0.5 vCPU, 1 GB RAM, 4 GB disk, single node, "free forever", no HA. Inactivity
  suspension rules are not on the page (**UNVERIFIED**). https://qdrant.tech/pricing/
- **Supabase Free:** 500 MB database per project, shared CPU with 500 MB RAM, 2 active projects, pauses after
  1 week of inactivity, 5 GB egress plus 5 GB cached egress. The pricing page does not mention pgvector; pgvector
  availability on Supabase is **UNVERIFIED** here. https://supabase.com/pricing
- **Neon Free:** 100 projects, 1 GB storage per project (20 GB total), 100 CU-hours per project per month,
  autoscale up to 2 CU (8 GB RAM), scale-to-zero after 5 minutes (cannot be disabled), pgvector included.
  https://neon.com/pricing

Pros/cons:
- **pgvector:** one database for metadata, OCR text, EXIF, and vectors. You can do hybrid search with Postgres
  full-text plus vectors and enforce relational integrity. SQL and Postgres hardening (row-level security, roles)
  are portable security skills with high learning value, and the project is mature. Con: you need Postgres in
  dev and CI (use a Docker service container, which still works offline once the image is cached).
- **Qdrant:** the best filtering and the same API across embedded, server, and cloud. Embedded mode makes CI
  trivial. Con: OCR text and EXIF would live in a second store, or as payload.
- **Chroma / LanceDB:** easy embedded setup with less operational learning. Chroma's latest release is May 2026, which is slower cadence.
- **FAISS:** a library, not a store, so you would rebuild persistence and filtering yourself.
- **sqlite-vec:** pre-1.0. Fine for a toy project, risky for a portfolio "secure" story.

**Recommendation:** pgvector on Postgres, hosted on Neon Free. Hide it behind a `VectorStore` interface with an
in-memory fake for unit tests, and run a pgvector Docker service for integration tests. Qdrant local mode is the
fallback if Postgres proves heavy.

---

## 3. OCR on CPU

| Option | Latest (date) | License | Footprint | Install on Mac / Docker |
|---|---|---|---|---|
| Tesseract via `pytesseract` | tesseract 5.5.5 (2026-11-26, GitHub); pytesseract 0.3.13 (2024-08-16) | Apache-2.0 | native binary plus per-language `traineddata` (sizes **UNVERIFIED**); low RAM | `brew install tesseract` / `apt-get install tesseract-ocr`; py3 wheel. The wrapper calls a subprocess, so pin the binary in Docker |
| RapidOCR (PaddleOCR models converted to ONNX) | rapidocr 3.10.0 (2026-10-08) | Apache-2.0 (code and bundled models) | py3 wheel 27.3 MB, which bundles the default models; runs on onnxruntime | `pip install rapidocr onnxruntime`; no system packages |
| EasyOCR | 1.7.2 (2024-09-24) | Apache-2.0 | requires torch; downloads detector and recognizer weights at first run (sizes **UNVERIFIED**) | pip only, but torch is heavy; last release more than 2 years ago |
| PaddleOCR | paddleocr 3.8.0 (2026-12-03), paddlepaddle 3.3.1 (2026-03-26) | Apache-2.0 | paddlepaddle macOS arm64 wheel 104.5 MB plus models | cp312/cp313 wheels exist; heavy framework |

RapidOCR source: https://github.com/RapidAI/RapidOCR (accessed 2026-12-05).
Accuracy notes: there is no first-party head-to-head benchmark I could verify today (**UNVERIFIED**).
The common view is that PaddleOCR-family detectors (and therefore RapidOCR) handle scene text and stylized text
better than Tesseract, while Tesseract is strong on clean document text. SightGuard should measure this with
its own eval set (low-contrast, tiny, rotated, and steganographic-style text).

**Recommendation:** RapidOCR on onnxruntime as the primary engine. It shares the ONNX runtime with the
embedder, needs no system binary, and does not pull in torch. Tesseract is an optional second engine behind an
`OcrEngine` interface (useful for low-contrast "hidden text" cross-checks). CI uses a fake OCR engine plus a
small golden-image integration test.

---

## 4. LLMs with tool calling

### Local
- **Ollama:** v0.40.21 (2026-12-04, GitHub releases). Python client `ollama` 0.6.5 (2026-12-03), MIT.
  Tool calling goes through `/api/chat` with a `tools` array and returns `tool_calls`. Single, parallel, and
  agent-loop patterns are documented, and the Python SDK can build tool schemas from type hints.
  All documented examples use `qwen3`. https://docs.ollama.com/capabilities/tool-calling (accessed 2026-12-05)
- **llama.cpp `llama-server`:** v1.1.1 (2026-12-04). OpenAI-compatible `/v1/chat/completions` with `tools`, and it
  requires `--jinja`. Native handlers exist for Llama 3.x, Qwen 2.5, Hermes, Mistral Nemo, GPT-OSS, and others,
  with a generic fallback for the rest. Parallel calls are off by default.
  https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md (accessed 2026-12-05).
  `llama-cpp-python` 0.3.38 (2026-11-23) ships an sdist only (no wheels), so it compiles on install.

Small tool-capable models (Ollama library download sizes, Q4 default tags, accessed 2026-12-05):

| Model tag | Params | Download | Notes |
|---|---|---|---|
| `qwen3:0.6b` | 0.6B | 523 MB | only one plausibly inside a 1–2 GB host; weak tool use (**UNVERIFIED** quality) |
| `qwen3:1.7b` | 1.7B | 1.4 GB | |
| `qwen3:4b` | 4B | 2.5 GB | good dev default on an M-series Mac |
| `qwen3:8b` | 8B | 5.2 GB | best local quality at this size |
| `llama3.2:1b` / `:3b` | 1B / 3B | 1.3 / 2.0 GB | 128K context; Llama community license (**UNVERIFIED** today) |
| `qwen4:35b-a3b` | 35B MoE | ~37 GB | newest Qwen (Apache-2.0), far too large here |

Sources: https://ollama.com/library/qwen3, https://ollama.com/library/llama3.2, https://ollama.com/library/qwen4 (accessed 2026-12-05).
Runtime RAM is roughly the download size plus KV cache (**UNVERIFIED** rule of thumb). None of these fit beside the
embedder and OCR in 512 MB, so local LLMs are a dev-only option.

### Hosted free tiers
- **Google Gemini API (AI Studio):** a free tier exists for Flash and Flash-Lite models, among them `gemini-3.8-flash`,
  `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, and `gemini-2.5-flash-lite`.
  https://aistudio.google.com/docs/pricing (accessed 2026-12-05).
  The public rate-limit page does not list per-model free RPM/TPM/RPD for Flash models. It says limits apply per
  project and are shown in AI Studio, and that RPD resets at midnight Pacific. Exact numbers are **UNVERIFIED**.
  https://aistudio.google.com/docs/rate-limits.
  **Training:** for Unpaid Services, Google uses submitted content and responses "to provide, improve, and
  develop" its products, and human reviewers may read inputs and outputs. The terms say not to send sensitive or
  personal data. In the EEA, UK, and Switzerland, paid-data terms apply to all usage. Terms effective 2026-03-23:
  https://aistudio.google.com/docs/terms (accessed 2026-12-05).
- **Groq:** the public limits table is labelled "Developer plan base limits". Examples: `openai/gpt-oss-20b` and
  `-120b` at 30 RPM, 1K RPD, 8K TPM, 200K TPD; `qwen/qwen3.8-27b` the same. Free-plan limits are only shown in
  account settings, so they are **UNVERIFIED**. https://console.groq.com/docs/rate-limits (accessed 2026-12-05).
  **Data:** by default Groq does not retain inference inputs or outputs. They may be logged up to 30 days for
  errors or abuse, and Zero Data Retention is available. Data is stored in GCP US. The page does not state a
  training policy (**UNVERIFIED**). https://console.groq.com/docs/your-data (accessed 2026-12-05).
- A third option (e.g. OpenRouter free models) was not researched: **UNVERIFIED**.

**Recommendation:** use an `LLMProvider` interface with three implementations:
(1) `ScriptedProvider`, a deterministic mock and the CI default;
(2) `OllamaProvider` with `qwen3:4b` for local dev;
(3) one hosted provider for the public demo.
Groq fits best for privacy (no retention by default, ZDR option). Gemini free tier is fine as long as demo inputs
are never sensitive, because free-tier data is used for product improvement. Keep the hand-written agent loop
provider-agnostic, using an OpenAI-style `tools` schema.

---

## 5. MCP

- **SDK:** PyPI `mcp` 2.3.0 (2026-10-02; GitHub `modelcontextprotocol/python-sdk` v2.3.0), MIT, py3 wheel,
  Python >=3.10. Whether 2.3.0 fully implements spec 2026-07-28 is **UNVERIFIED**; check the changelog before pinning.
- **Current spec revision: 2026-07-28** (schema `schema/2026-07-28/schema.ts`). Notable changes: the protocol is
  stateless with per-request capability and version metadata in `_meta`, there are no server-initiated
  requests, and Tasks, Skills, and MCP Apps are opt-in extensions.
  https://modelcontextprotocol.io/specification/latest (accessed 2026-12-05)
- **Transports:** `stdio` (newline-delimited JSON-RPC to a client-launched subprocess) and **Streamable HTTP**
  (each message is a POST to a single endpoint; replies come as JSON or a request-scoped SSE stream; metadata
  is mirrored into headers such as `MCP-Protocol-Version` and `Mcp-Method`).
  https://modelcontextprotocol.io/specification/2026-07-28/basic/transports (accessed 2026-12-05)
- **Authorization** (optional; applies to HTTP transports; stdio SHOULD take credentials from the environment instead):
  the MCP server is an OAuth 2.1 resource server and MUST publish Protected Resource Metadata (RFC 9728).
  Clients MUST send RFC 8707 `resource` indicators and use PKCE. Client ID Metadata Documents are SHOULD, and
  Dynamic Client Registration is deprecated. Clients validate `iss` per RFC 9207. Servers MUST validate token
  audience and MUST NOT accept or pass through foreign tokens. Scope challenges use `WWW-Authenticate` with
  401/403 and step-up.
  https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization (accessed 2026-12-05)
- **Security best practices** (confused deputy, token passthrough, SSRF, state-handle hijacking, local server
  compromise, OAuth URL validation, mix-up, scope minimization):
  https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices (accessed 2026-12-05)

**Recommendation:** use the official `mcp` SDK with stdio first (local, no auth surface). Add Streamable HTTP
later behind bearer-token auth with audience validation, and turn the best-practices page into a threat-model
checklist.

---

## 6. Prompt-injection classifiers (CPU)

| Model | Size | License | Gated | Notes |
|---|---|---|---|---|
| `meta-llama/Llama-Prompt-Guard-2-22M` | 283 MB safetensors | Llama 4 Community License ("Built with Llama" attribution) | **Yes**, manual approval; the form asks for legal name, DOB, and organization | DeBERTa-xsmall base; binary benign/malicious; 512-token window (chunk longer text); English-centric; no CPU benchmark published |
| `meta-llama/Llama-Prompt-Guard-2-86M` | 1.12 GB | same | Yes (manual) | multilingual; probably too big for a 1 GB host |
| `protectai/deberta-v3-base-prompt-injection-v2` | 738 MB (ONNX export included in repo) | Apache-2.0 | **No** | ready-made `onnx/model.onnx` fits the onnxruntime stack |
| `protectai/deberta-v3-small-prompt-injection-v2` | 568 MB (ONNX included) | Apache-2.0 | Yes ("auto", click-through) | smaller and also has ONNX |

Sources: HF model API and model card https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M,
https://huggingface.co/protectai/deberta-v3-base-prompt-injection-v2 (accessed 2026-12-05).
Groq also hosts both Prompt Guard 2 models (30 RPM / 14.4K RPD in its Developer-plan table), but that sends image
OCR text to a third party.

**Recommendation:** use ProtectAI deberta-v3-base v2 through its ONNX file on onnxruntime: no gating, Apache-2.0,
and a reproducible download in CI with a pinned revision. Layer it with deterministic heuristics (regex for
instruction-like phrases, invisible-text and contrast checks), because classifier false negatives are expected.
Prompt Guard 2 22M is an optional second opinion if gated access is acceptable. Report precision and recall on
SightGuard's own eval set; do not quote vendor metrics.

---

## Recommended AI stack

| Layer | Choice | Fallback / CI default |
|---|---|---|
| Inference runtime | onnxruntime 1.32.0 (no torch in prod image) | same |
| Image–text embeddings | CLIP ViT-B-32 ONNX (fastembed 0.9.1 or plain ORT), 512-d | hash-based mock embedder |
| Vector store | Postgres + pgvector 0.8.x on Neon Free | in-memory fake; pgvector Docker in integration CI |
| OCR | RapidOCR 3.10.0 (ONNX) | Tesseract 5.5.5 as second engine; fake OCR in unit tests |
| Injection classifier | protectai/deberta-v3-base-prompt-injection-v2 (ONNX) + heuristics | Prompt Guard 2 22M (gated), heuristics-only in CI |
| Agent LLM (dev) | Ollama 0.40.x + `qwen3:4b` | `llama3.2:3b` |
| Agent LLM (demo) | Groq free plan (no retention by default) | Gemini free tier, non-sensitive data only |
| Agent LLM (CI) | Scripted deterministic provider | none |
| MCP | `mcp` 2.3.0, spec 2026-07-28, stdio first | Streamable HTTP + OAuth/bearer later |
| Hosting RAM budget | ~1–1.5 GB (CLIP ~1 GB est. + OCR + classifier, lazy-loaded) | drop classifier to heuristics on a 512 MB host |
