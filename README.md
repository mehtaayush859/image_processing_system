# SightGuard

SightGuard is a secure image-processing service that treats every uploaded image as hostile input. It exposes the
same transform API over gRPC and REST, enforces authentication and resource limits before any pixel work, and
decodes images inside a resource-limited sandbox process.

The project began as a two-file gRPC image server. It is being rebuilt in milestones into a security-focused,
AI-enabled image platform. The planned features are a pre-flight prompt-injection scanner for images sent to
multimodal models, multimodal search, and agent tooling exposed over the Model Context Protocol (MCP).

## Contents

- [Status](#status)
- [Features](#features)
- [Architecture](#architecture)
- [Security model](#security-model)
- [Getting started](#getting-started)
- [Usage](#usage)
- [Configuration](#configuration)
- [Production checklist](#production-checklist)
- [API reference](#api-reference)
- [Project layout](#project-layout)
- [Development](#development)
- [Roadmap](#roadmap)

## Status

| Milestone | Scope | State |
|---|---|---|
| M0 | Packaging, strict tooling, CI, hardened container, characterization tests | Complete |
| M1 | Hardened core service: gRPC and REST, sandbox, API keys, limits, CLI | Complete |
| M2 | Postgres and pgvector storage, audit log, key revocation, rate limiting | Complete |
| M3 | Asynchronous ingestion: Postgres job queue, worker, idempotent uploads, metadata allowlist | Complete |
| M4 | Pre-flight prompt-injection scanner: multi-resolution OCR, rules, optional classifier, quarantine | Complete |
| M5 | Hybrid search: CLIP image embeddings (ONNX, in the sandbox, clean images only) and OCR keyword search, fused with RRF | Complete |
| M6 | RAG chat: `POST /v1/ask` and `sightguard ask` answer from your images' OCR text with a local LLM (Ollama), spotlighted context and validated citations | Complete |
| M7 | Tool-calling agent (`sightguard agent`) and MCP server (`sightguard-mcp`) over one least-privilege tool registry, with budgets, confirmation and a pinned tool manifest | Complete |
| M8 | Evaluation harness (`sightguard-eval`): scanner, retrieval, RAG and agent suites, JSON reports, a committed baseline and a CI regression gate | Complete |
| M9 | Observability: request IDs end to end, OpenTelemetry traces (API, worker, sandbox stages, model, RAG, agent, MCP), Prometheus metrics, a local Jaeger/Prometheus/Grafana stack; no user content in any signal | Complete |
| M10 | Web accounts (magic-link sign-in, cookie sessions with CSRF, self-service API keys) and the web app (React + TypeScript) | Complete |
| M11 | Web features: transforms and thumbnails in the browser, search filters and match reasons, browser and accessibility tests; faint-text scanner view; expired-credential cleanup | Complete |
| M12 | Server-side agent on the Agent page: runs as the signed-in user, pauses for Approve/Deny before every side effect, keeps conversations in memory only | Complete |
| M13 | Hosted launch: single-VM production stack; invite-only sign-up, admin commands, retention, Privacy/Terms | In progress |

## Features

- **Image transforms:**
  - Flip (horizontal or vertical).
  - Rotate, where positive degrees are clockwise and the canvas expands to fit.
  - Grayscale.
  - Resize.
  - An optional aspect-preserving thumbnail. The default is 256 x 256, and thumbnails are never upscaled.
- **Two transports, one behaviour:** gRPC (`sightguard.v1.ImageService`) and REST (`POST /v1/transform`) share a
  single application service. A contract test suite runs every case against both.
- **Authentication and authorization:** API keys with scopes, stored only as peppered HMAC digests, with optional
  expiry. Every endpoint denies access by default.
- **Resource limits:**
  - Byte, pixel and per-side limits.
  - An operation-count limit.
  - Per-request CPU, memory and wall-clock limits.
  - A global concurrency cap.
- **Safe output:** results are always re-encoded as PNG with metadata (EXIF, GPS, ICC profiles) removed. The original
  bytes are never returned.
- **Storage mode (optional, Postgres):** per-owner image storage with strict tenant isolation, API keys in the
  database with immediate revocation, an append-only audit log, per-owner quotas.
- **Asynchronous ingestion:** uploads return `202` at once; a separate worker decodes them in the sandbox, keeps
  only an allowlist of metadata (size, capture time; never GPS), and marks each asset `ready` or `rejected`.
  Re-uploading the same bytes returns the existing asset. Crashed or failing jobs are retried, then rejected.
- **Pre-flight prompt-injection scanner:** before an image can become `ready`, the worker reads its text with OCR
  at full size, through a contrast-equalised view (catching faint, near-background text), and at the small sizes
  vision models downscale to (catching image-scaling attacks that only appear after downscaling), scans metadata
  text too, and scores it with rules plus an optional local classifier
  (ProtectAI deberta-v3 v2). Suspicious images become `quarantined`: stored for review, never served.
  `GET /v1/assets/{id}/scan` explains the verdict. Offline: all models are local and pinned by SHA-256.
- **Hybrid search:** `POST /v1/search` finds your images by the words in them (Postgres full-text search on the
  OCR text) and, with the optional CLIP model, by what they show; or by `similar_to` one of your images. Rankings
  are fused with reciprocal rank fusion in one owner-scoped SQL statement. Only clean, `ready` images are ever
  embedded or returned; vectors and OCR text never leave the database.
- **RAG chat:** `POST /v1/ask` (and `sightguard ask`) answers a question from the OCR text of your clean images,
  using a local model through Ollama (off by default). Image text is fenced and escaped as untrusted data, the
  answer is reduced to plain text with links removed, and it must cite the images it used: an answer whose
  citations are missing or invented becomes "not found". Questions and answers are never logged.
- **Tool-calling agent:** `sightguard agent "make a thumbnail of my sprint whiteboard"` lets a local model use six
  least-privilege tools (search, asset info, scan report, ask, transform, thumbnail) through the REST API with the
  agent's own key. Every tool call is validated against a strict schema, loops and budgets stop runaway sessions,
  side effects need a "y" at the terminal, tool results reach the model as escaped untrusted data, and the answer
  may only cite images that a tool actually returned.
- **Web agent:** the Agent page runs the same loop and tools on the server, as the signed-in user, with a principal
  of its own (`agent:<run id>`: read, search, ask and transform, never upload or delete). Before every side effect
  the run pauses and the page shows the exact validated arguments; only a click on Approve, quoting a single-use
  random `call_id`, runs them. Unanswered cards expire after 10 minutes. Only a browser session may use it (an API
  key gets 403). The task, tool results, answer and images stay in the server's memory and are dropped 15 minutes
  after the run ends; the database keeps status, counts and a hash of the steps. One active run per user, a
  per-user start rate and a server-wide cap bound the load.
- **MCP server:** `sightguard-mcp` publishes the same tools to MCP hosts (Claude Desktop, IDEs) over stdio, or over
  local HTTP with a bearer token. The tool descriptions are pinned by hash, so any change is reviewed.
- **Evaluation harness:** `sightguard-eval` measures the scanner (precision, recall, false-positive rate per attack
  class), retrieval (Recall@k, MRR, nDCG per ranker on real Postgres), RAG (answer accuracy, citation precision,
  refusals, injection success) and the agent (task success, tool and argument accuracy, harms that got through).
  CI replays scripted model output and fails on any metric that regresses past the committed baseline; `--model`
  measures a real local model.
- **Rate limiting:** token buckets per client IP (before authentication) and per key (after), on both transports.
- **Command-line client:** `sightguard transform` for image operations, `sightguard ask` and `sightguard agent`,
  and `sightguard keys create|revoke`, `sightguard db migrate` and `sightguard access|users|assets` (invites,
  account disable/delete, image takedown) for administration.
- **Observability:** every request gets a server-made ID (`X-Request-ID` / `x-request-id`) that follows it into the
  audit log, the job queue and the worker's logs. OpenTelemetry traces cover both APIs, the ingest job, each
  sandboxed stage (decode, each OCR view, classifier, embed), model calls, RAG, agent steps, tool calls and MCP
  calls; Prometheus metrics count requests, refusals, sandbox runs, ingest outcomes and model tokens. Signals carry
  IDs, codes, counts and timings only, never image text, questions, answers or keys.
- **Operational basics:** the standard gRPC health service, `GET /healthz`, a container `HEALTHCHECK`, OpenAPI
  documentation at `/docs` (with `SIGHTGUARD_API_DOCS=true`), and structured JSON logs.

## Architecture

```mermaid
flowchart LR
    CLI[sightguard CLI] -->|gRPC| G[gRPC server<br/>auth interceptor]
    HTTP[HTTP client] -->|REST| R[FastAPI app<br/>body-size middleware]
    G --> S[ImageService<br/>authorize, log]
    R --> S
    S --> SB[Sandbox<br/>concurrency cap]
    SB -->|fork per request| C[Child process<br/>rlimits]
    C --> P[Imaging pipeline<br/>format gate, limits,<br/>simulation, ops, encode]
```

A request flows through these stages:

1. **Transport:**
   - REST rejects oversized bodies before buffering them.
   - gRPC enforces explicit message-size limits.
   - Both authenticate the API key and check the required scope before the request body is parsed.
2. **Service:** the shared `ImageService` checks authorization again and records a structured log event. The log
   contains identifiers and enumerations only, never header values or file names.
3. **Sandbox:** the request runs in a fresh child process started from a preloaded forkserver. The child applies
   operating-system resource limits to itself before reading any input. The parent kills it if it exceeds its wall-clock
   budget.
4. **Pipeline:** inside the child, the image passes the format gate and the header-based pixel check. Then the
   operation chain is simulated and executed, and the result is re-encoded.

## Security model

The service applies defence in depth to untrusted file parsing. Each layer assumes the previous one may fail.

| Layer | Control | Threat addressed |
|---|---|---|
| Boundary | API key with scopes, checked before body parsing; strict schemas that reject unknown fields | Unauthenticated use, mass assignment |
| Size | Byte cap enforced from `Content-Length` and from streamed chunks; gRPC receive limit | Memory exhaustion from large uploads |
| Format | Format decided by magic bytes; only JPEG, PNG and WebP decoders are enabled | Exploits in rarely used image parsers, MIME spoofing |
| Header check | Image dimensions are read from the header and checked before decoding | Decompression bombs |
| Simulation | Every intermediate output size is computed before any pixel operation runs | Transform bombs (for example 1 x 1 resized to 30000 x 30000), rotation amplification |
| Sandbox | Child process with `RLIMIT_CPU`, `RLIMIT_AS` (Linux), `RLIMIT_FSIZE=0` and `RLIMIT_CORE=0`; wall-clock kill; concurrency cap | Parser crashes, runaway CPU or memory, file writes |
| Output | PNG re-encode without metadata; stable error codes with server-written messages | Polyglot payloads, metadata leakage, internal error disclosure |
| Transport | Loopback bind by default; TLS required for any other interface | Network exposure, plaintext traffic |
| Tenancy | Owner taken from the key, never the request; every asset query filtered by owner; 404 for other owners' assets | IDOR / broken object-level authorization |
| Database | Servers use a least-privilege role (insert-only audit log, no key writes); audit log protected by triggers | Key minting or audit tampering after an API compromise |
| Abuse | Per-IP and per-key token buckets; 429 with `Retry-After` | Key brute force, resource exhaustion |
| Logging | Single-line JSON with escaped control characters; secret-like fields redacted | Log injection and forgery |
| Telemetry | Request IDs made by the server, never taken from clients; a client's `traceparent` is only linked (not the parent) unless trusted; baggage never read or sent; spans hold IDs, codes, counts and timings, never request content or exception messages; bounded metric labels (route templates, known methods); `/metrics` on loopback by default; OTLP over TLS off-host; framework and MCP SDK auto-telemetry off | Data leakage through traces, trace injection and forced sampling, metric cardinality blow-up |
| Injection scan | OCR at native and model-input sizes, metadata text, rules and optional classifier; fail closed; database trigger allows `ready` only with a clean report | Prompt injection through image text, image-scaling attacks, metadata injection |
| Search isolation | Every ranker filters by owner and `ready` before ranking; index rows only for assets with a clean report (trigger), written only by the worker; vectors never returned; queries never logged | Cross-tenant retrieval, searching quarantined content, embedding exfiltration, query data in logs |
| RAG output and input | Retrieval reuses the owner- and `ready`-filtered search; image text wrapped in escaped `<untrusted_data>` blocks under a fixed system policy; answers stripped of control/bidi characters, markdown images, links and URLs; citations must name sources actually given, else fail closed; one bounded LLM call, no tools; concurrency cap, output and context budgets, DB transaction closed before the model call; LLM client ignores proxies, refuses redirects, caps the reply, plain http only to loopback | Indirect prompt injection, data exfiltration via rendered links, hallucinated or forged citations, terminal escape injection, unbounded LLM consumption |
| Model supply chain | Every model file pinned by SHA-256 and verified at worker and API start-up; no downloads at runtime | Tampered or swapped models |

**API key design:**
- Keys have the form `sg_<12-hex id>_<43-char secret>`, and the secret carries 256 bits of entropy.
- The server stores only `HMAC-SHA256(pepper, id.secret)`. The pepper is supplied through the environment, so a leaked
  key list cannot be used to authenticate.
- Comparisons are constant-time. Unknown key IDs are compared against a decoy digest, so response timing does not reveal
  which IDs exist.

**Measured:** the audit's transform bomb (a 1 x 1 PNG resized to 30000 x 30000) consumed 6 seconds and about 2.7 GB
of memory on the original server. SightGuard rejects the same request with HTTP 422 in about 0.18 seconds.

**Known limitations:**
- Rate limits are per process; multiple replicas need a shared store (planned with M10).
- Tenant isolation is enforced in the repository layer, not with Postgres row-level security.
- Retention jobs for assets and audit events are not implemented yet.
- The injection scanner is a filter, not a guarantee: OCR misses stylised or adversarially perturbed text, the
  rules and classifier are English-centric, and bilinear/bicubic scaling attacks are only partly covered. A
  contrast-equalised view (CLAHE) reads faint text on flat backgrounds; text that differs from its background only
  in hue, not brightness, is still missed. On the eval set it catches 24 of 24 attack images with no false
  positives on 21 benign ones; quarantined assets have no release flow yet.
- Output checks cannot tell an injected phrase from a quote: an obedient model that repeats an attacker's text with
  a valid citation gets past them (M8 RAG and agent suites). Links, raw HTML and bare domains with a path or a
  subdomain are removed; a bare two-part name (`evil.example`) stays, as it looks like a file name.
- macOS does not enforce `RLIMIT_AS`, so on macOS development machines memory is bounded only by the wall-clock and
  CPU limits. Linux, containers and Kubernetes enforce all limits.

## Getting started

### Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/)
- Docker (optional; used for the container image, Semgrep and image scanning)

### Install

```bash
uv sync --frozen    # install pinned dependencies from uv.lock
make proto          # generate gRPC/protobuf modules from proto/
```

### Create an API key

The server needs a pepper (a secret of at least 32 characters) and a list of key records. Clients use the raw key.

```bash
export SIGHTGUARD_API_KEY_PEPPER="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run sightguard keys create --scope transform --expires-days 90
```

The command prints a JSON object with two fields:
- `key` is shown once and is given to the client as `SIGHTGUARD_API_KEY`.
- `record` contains only the hash and is added to the server's `SIGHTGUARD_API_KEYS` list.

```bash
export SIGHTGUARD_API_KEYS='[{"id": "...", "hash": "...", "scopes": ["transform"], "expires_at": "..."}]'
export SIGHTGUARD_API_KEY='sg_...'
```

### Storage mode (Postgres)

With a database the server stores images per owner, keeps keys in Postgres (revocable), and writes an audit log.
Keys then come only from the database; environment keys are refused.

```bash
cp .env.example .env               # set the three SIGHTGUARD_DB_*_PASSWORD values
make db-up                         # Postgres 17 + pgvector on 127.0.0.1:5432
export SIGHTGUARD_ADMIN_DATABASE_URL="postgresql://sightguard_admin:<admin pw>@127.0.0.1:5432/sightguard"
export SIGHTGUARD_DATABASE_URL="postgresql://sightguard_app:<app pw>@127.0.0.1:5432/sightguard"
export SIGHTGUARD_BLOB_DIR=./data/blobs
uv run sightguard db migrate
uv run sightguard keys create --db --owner alice --scope assets:read --scope assets:write
uv run sightguard keys revoke <key_id>    # takes effect on the next request

# In a second terminal: the ingest worker, as the worker role, with the same blob directory.
SIGHTGUARD_DATABASE_URL="postgresql://sightguard_worker:<worker pw>@127.0.0.1:5432/sightguard" \
  SIGHTGUARD_BLOB_DIR=./data/blobs uv run sightguard-worker
```

Upload flow: `POST /v1/assets` returns `202` with `status: received` and a `Location` header. Poll
`GET /v1/assets/{id}` until `status` is `ready`, `quarantined` (`injection_suspected`) or `rejected` (with
`status_reason`); only a `ready` asset's `/content` returns the PNG (otherwise `409 not_ready`).
`GET /v1/assets/{id}/scan` returns the scan report. Run more worker processes to scale; each job is processed
once (`FOR UPDATE SKIP LOCKED`), and a job whose worker dies is retried after its lease (`SIGHTGUARD_INGEST__*`).

Migrations and key administration use the admin URL. The servers connect as `sightguard_app`, which can read keys
and only insert audit rows; a trigger also blocks changes to the audit log for every role. The worker connects as
`sightguard_worker`, which can update only an asset's status and derived fields (never its owner or hash), insert
(never change) scan reports, and cannot read keys or the audit log.

Optional classifier: `uv sync --extra classifier`, `uv run python scripts/fetch_models.py --model deberta models/` (738 MB, pinned
revision, SHA-256 verified), then start the worker with `SIGHTGUARD_SCAN__CLASSIFIER=deberta` and
`SIGHTGUARD_SCAN__MODEL_DIR=models`. Without it the scanner runs OCR and rules only.

Search: keys need the `search` scope. By default search is keyword-only (OCR text). For image similarity, fetch
CLIP (`uv run python scripts/fetch_models.py --model clip models/`), `uv sync --extra search` for the API, and
set `SIGHTGUARD_SEARCH__EMBEDDER=clip` and `SIGHTGUARD_SEARCH__MODEL_DIR=models` for both the worker and the API.
Images ingested before the embedder was enabled have no vector (no backfill yet).

Ask (RAG): install [Ollama](https://ollama.com), `ollama pull qwen3:4b` (about 2.5 GB), start the API with
`SIGHTGUARD_LLM__PROVIDER=ollama`, and create a key with `--scope ask`. Without a provider `/v1/ask` returns
`503 unavailable`; everything else works as before.

```bash
uv run sightguard keys create --db --owner alice --scope ask --scope assets:write
SIGHTGUARD_API_KEY=<key> uv run sightguard ask "when is the quarterly report due?"
SIGHTGUARD_API_KEY=<key> uv run sightguard ask            # one question per line; empty line quits
```

Agent: talks to Ollama directly (`SIGHTGUARD_LLM__PROVIDER=ollama`; a model with tool calling, such as `qwen3:4b`)
and to the API with its own key. Give that key only the scopes the agent needs. Image tools are offered only with
`--output-dir`, and each run asks for confirmation on the terminal (piped input always declines).

```bash
uv run sightguard keys create --db --owner alice --scope search --scope assets:read --scope transform
export SIGHTGUARD_LLM__PROVIDER=ollama SIGHTGUARD_API_KEY=<key>
uv run sightguard agent "find my sprint whiteboard and tell me the deadline"
uv run sightguard agent "make a 128px thumbnail of my roadmap image" --output-dir out/ -v   # -v logs each tool call
```

MCP server (`uv sync --extra mcp`): it calls the API with its own `SIGHTGUARD_API_KEY`. For a desktop host, add
it as a stdio server: command `uv`, args `run --directory /path/to/repo sightguard-mcp`, env
`SIGHTGUARD_API_KEY`. For local HTTP:

```bash
T=$(openssl rand -hex 32)                     # give T to the MCP client as "Authorization: Bearer $T"
export SIGHTGUARD_MCP__TOKEN_SHA256=$(printf %s "$T" | shasum -a 256 | cut -d' ' -f1)
uv run sightguard-mcp --transport http        # http://127.0.0.1:8765/mcp, loopback only
```

## Usage

### gRPC server and CLI

```bash
uv run sightguard-grpc            # listens on 127.0.0.1:50052

uv run sightguard transform examples/sample.jpg -o out.png \
    --op rotate:90 --op grayscale --op resize:800x800 --thumbnail 128x128
```

The CLI accepts these operations and options:

| Argument | Meaning |
|---|---|
| `--op flip:horizontal` / `--op flip:vertical` | Mirror the image |
| `--op rotate:DEGREES` | Rotate clockwise; negative values rotate counter-clockwise |
| `--op grayscale` | Convert to grayscale |
| `--op resize:WIDTHxHEIGHT` | Resize to exact dimensions |
| `--thumbnail WIDTHxHEIGHT` | Also write `OUTPUT.thumb.png` |
| `--target HOST:PORT` | Server address (default `localhost:50052`, or `SIGHTGUARD_TARGET`) |
| `--ca-cert PATH` | Connect over TLS, trusting the given CA certificate |
| `--force` | Overwrite existing output files |

Operations are applied in the order given. The API key is read from `SIGHTGUARD_API_KEY` and is never accepted as a
command-line argument.

### REST server

```bash
uv run sightguard-rest            # listens on http://127.0.0.1:8000 (docs at /docs with SIGHTGUARD_API_DOCS=true)

curl -H "Authorization: Bearer $SIGHTGUARD_API_KEY" \
     -F image=@examples/sample.jpg \
     -F 'spec={"ops":[{"op":"flip","axis":"horizontal"},{"op":"rotate","degrees_cw":90}],"thumbnail":{}}' \
     http://127.0.0.1:8000/v1/transform
```

### Web app

The web app (`web/`: Vite, React, TypeScript) signs people in with an emailed link; the browser holds an HttpOnly
session cookie and never an API key. For local development, mail goes to a Mailpit catcher:

```bash
make mail-up                     # inbox at http://127.0.0.1:8025
make web-install web-build       # builds web/dist
# API in storage mode, also serving the app (see .env.example "Web accounts"):
SIGHTGUARD_WEB__PUBLIC_URL=http://localhost:8000 SIGHTGUARD_WEB__COOKIE_SECURE=false \
SIGHTGUARD_WEB__STATIC_DIR=web/dist SIGHTGUARD_MAIL__HOST=127.0.0.1 SIGHTGUARD_MAIL__PORT=1025 \
SIGHTGUARD_MAIL__SECURITY=none uv run sightguard-rest
```

Open http://localhost:8000: signed-out visitors see the landing page (what SightGuard does, how it works, its
security model) with the sign-in form in the hero; signed-in users see their library at the same address. Enter any
address and follow the link from Mailpit. The landing page's example images come from
`uv run python scripts/make_landing_images.py web/public/examples --scan`, which also prints the real scanner
result for each (it uses the web app's font, so run `npm ci` in `web/` first); update
`web/src/pages/landing/examples.ts` if those results change. For hot reload, run `make web-dev`
(port 5173, proxying `/v1` to :8000) with `SIGHTGUARD_WEB__PUBLIC_URL=http://localhost:5173`. After changing a REST
route, run `make openapi` to regenerate `web/openapi.json` and the client types (CI fails if they are stale).

To try the edge cases (injection, size limits, pixel bombs, wrong formats, duplicates, parallel uploads), create a
key with `assets:read` and `assets:write` on the API keys page, then run
`SIGHTGUARD_API_KEY=... uv run python scripts/make_edge_cases.py examples/edge-cases --upload http://localhost:8000`.
It writes the files (you can also drag them into the library) and prints expected against actual for each.

In the app, **Search** keeps its state in the URL (words or a similar image, upload dates, "no scanner findings"),
says why each image matched (text match or looks similar, with its rank) and offers "Find similar" when image
similarity is on. **Tools** rotates, flips, resizes, greyscales and thumbnails a local file or one of your ready
images (the Transform link on an image) through `POST /v1/transform`; results are downloaded, never stored.
**Agent** (needs `SIGHTGUARD_LLM__PROVIDER=ollama`) takes a task such as "make a thumbnail of my March invoice",
lists each step, and stops with an Approve / Deny card before anything that makes an image; images it made are
downloaded from the run while it is kept (15 minutes after it ends). Without a model the page says it is off.

Browser tests (Playwright + axe, WCAG 2.2 A/AA) run the real API and worker on a scratch database
(`scripts/e2e_stack.py`) and read sign-in links from Mailpit:

```bash
make db-up mail-up
export SIGHTGUARD_TEST_ADMIN_DATABASE_URL=postgresql://sightguard_admin:<password>@127.0.0.1:5432/postgres
make web-e2e-install             # Chromium into web/.playwright-browsers (gitignored), once
make web-e2e                     # builds web/dist, starts the stack, runs the suite, drops the database
```

### Docker

```bash
make docker
docker run --rm --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  -e SIGHTGUARD_API_KEY_PEPPER -e SIGHTGUARD_API_KEYS \
  -e SIGHTGUARD_ALLOW_INSECURE_BIND=true \
  -p 127.0.0.1:50052:50052 sightguard:dev
```

Container setup:
- **Runtime user:** the image runs as an unprivileged user (UID 10001), with `pip` removed and OS packages patched at
  build time.
- **Network:** inside the container the server binds to all interfaces. Provide TLS files through
  `SIGHTGUARD_TLS_CERT_FILE` and `SIGHTGUARD_TLS_KEY_FILE`. Alternatively, set `SIGHTGUARD_ALLOW_INSECURE_BIND=true`
  when TLS is terminated by a proxy or service mesh.
- **`/tmp` mount:** a writable `/tmp` (tmpfs) is required for the sandbox's forkserver socket.

### Observability

Request IDs and JSON log correlation are always on. Traces and metrics are off until configured.

```bash
uv sync --extra otel                                   # OpenTelemetry SDK + OTLP exporter
docker compose --profile observability up -d           # Jaeger, Prometheus, Grafana (loopback only)
export SIGHTGUARD_TELEMETRY__OTLP_ENDPOINT=http://127.0.0.1:4317
SIGHTGUARD_TELEMETRY__METRICS_PORT=9464 uv run sightguard-rest      # 9465 gRPC, 9466 worker, 9467 MCP
SIGHTGUARD_TELEMETRY__METRICS_PORT=9466 uv run sightguard-worker    # with the worker's DB URL (above)
```

- Every response carries `X-Request-ID` (gRPC: `x-request-id` metadata). Search the JSON logs for it to follow one
  upload through the API, the audit log and the worker.
- Jaeger (http://127.0.0.1:16686): service `sightguard-rest` shows `POST /v1/assets`; `sightguard-worker` shows
  `ingest.job` with `sandbox.run` and the replayed `ingest.decode` / `ingest.scan.ocr.<view>` / `ingest.normalize`
  stages, linked back to the upload's span. `/v1/ask` shows `rag.ask > rag.retrieve > search.rank` and
  `chat <model>`; the agent shows `invoke_agent > agent.step > execute_tool <tool>`.
- Prometheus (http://127.0.0.1:9090) scrapes the ports above on the host (on Linux, set
  `SIGHTGUARD_TELEMETRY__METRICS_HOST=172.17.0.1`). Grafana (http://127.0.0.1:3000, user `admin`,
  `SIGHTGUARD_GRAFANA_ADMIN_PASSWORD`) has a provisioned "SightGuard overview" dashboard.

## Configuration

All configuration comes from environment variables with the `SIGHTGUARD_` prefix; see `.env.example`.

| Variable | Default | Description |
|---|---|---|
| `SIGHTGUARD_API_KEY_PEPPER` | required | Server secret mixed into key hashes (minimum 32 characters) |
| `SIGHTGUARD_API_KEYS` | `[]` | JSON list of key records produced by `sightguard keys create` |
| `SIGHTGUARD_GRPC_BIND` | `127.0.0.1:50052` | gRPC bind address |
| `SIGHTGUARD_REST_HOST` / `SIGHTGUARD_REST_PORT` | `127.0.0.1` / `8000` | REST bind address |
| `SIGHTGUARD_TLS_CERT_FILE` / `SIGHTGUARD_TLS_KEY_FILE` | unset | PEM files; required for non-loopback binds |
| `SIGHTGUARD_ALLOW_INSECURE_BIND` | `false` | Permit plaintext on non-loopback interfaces |
| `SIGHTGUARD_LIMITS__MAX_BYTES` | `10485760` | Maximum upload size in bytes |
| `SIGHTGUARD_LIMITS__MAX_PIXELS` | `25000000` | Maximum pixels for input and every intermediate output |
| `SIGHTGUARD_LIMITS__MAX_SIDE` | `8192` | Maximum width or height |
| `SIGHTGUARD_LIMITS__MAX_OPS` | `10` | Maximum operations per request |
| `SIGHTGUARD_LIMITS__WALL_SECONDS` | `30` | Wall-clock budget per request |
| `SIGHTGUARD_LIMITS__CPU_SECONDS` | `20` (worker: `60`) | CPU budget per request, summed over threads; the worker refuses to start unless it is at least the wall budget times its threads (`SCAN__OCR_THREADS`, `SEARCH__THREADS`) |
| `SIGHTGUARD_LIMITS__MEMORY_BYTES` | `1610612736` (worker: `4294967296`) | Address-space limit per request (Linux); the worker needs more for the OCR and classifier runtimes |
| `SIGHTGUARD_LIMITS__MAX_CONCURRENCY` | `4` | Concurrent sandboxed requests |
| `SIGHTGUARD_DATABASE_URL` / `SIGHTGUARD_BLOB_DIR` | unset | Storage mode; set both (app role URL, blob directory) |
| `SIGHTGUARD_DB_POOL_SIZE` | `10` | Connections per server process |
| `SIGHTGUARD_MAX_ASSETS_PER_OWNER` | `1000` | Asset quota per owner |
| `SIGHTGUARD_RATE_LIMITS__IP_PER_MINUTE` / `__IP_BURST` | `300` / `60` | Per-client-IP limit, applied before authentication |
| `SIGHTGUARD_RATE_LIMITS__KEY_PER_MINUTE` / `__KEY_BURST` | `120` / `30` | Per-key limit, applied after authentication |
| `SIGHTGUARD_SCAN__THRESHOLD` | `0.5` | Worker: risk score at or above which an asset is quarantined |
| `SIGHTGUARD_SCAN__CLASSIFIER` / `__MODEL_DIR` | `none` / unset | Worker: `deberta` enables the optional classifier (needs the model directory) |
| `SIGHTGUARD_SCAN__VIEW_SIZES` / `__RESAMPLERS` | `[224,336,768,1024]` / `["nearest","bicubic"]` | Worker: downscaled views OCR'd besides the native image |
| `SIGHTGUARD_SEARCH__EMBEDDER` / `__MODEL_DIR` | `none` / unset | Worker and API: `clip` enables image embeddings and vector search (needs the model directory) |
| `SIGHTGUARD_SEARCH__CANDIDATES` / `__RRF_K` | `100` / `60` | Candidates per ranker before fusion; RRF constant |
| `SIGHTGUARD_SEARCH__STATEMENT_TIMEOUT_MS` | `2000` | Per-search database time budget (503 `busy` when exceeded) |
| `SIGHTGUARD_AGENT__MAX_STEPS` / `__MAX_TOOL_CALLS` | `8` / `12` | Agent: model calls and tool calls per session |
| `SIGHTGUARD_AGENT__MAX_TOKENS` / `__WALL_SECONDS` | `40000` / `120` | Agent: tokens (prompt + output, summed over steps) and wall time per session |
| `SIGHTGUARD_MCP__HOST` / `__PORT` | `127.0.0.1` / `8765` | MCP HTTP transport; the host must be loopback |
| `SIGHTGUARD_MCP__TOKEN_SHA256` | unset | MCP HTTP: SHA-256 (hex) of the bearer token; required for `--transport http` |
| `SIGHTGUARD_LLM__PROVIDER` / `__MODEL` | `none` / `qwen3:4b` | API: `ollama` enables `POST /v1/ask` with this model |
| `SIGHTGUARD_LLM__BASE_URL` | `http://127.0.0.1:11434` | Ollama URL; plain http only to a loopback host |
| `SIGHTGUARD_LLM__TIMEOUT_SECONDS` / `__MAX_OUTPUT_TOKENS` / `__CONTEXT_TOKENS` | `60` / `512` / `8192` | Per-call budgets |
| `SIGHTGUARD_RAG__TOP_K` / `__MAX_SOURCE_CHARS` / `__MAX_CONTEXT_CHARS` | `5` / `1500` / `6000` | Images retrieved and how much of their text reaches the model |
| `SIGHTGUARD_RAG__MAX_CONCURRENT` | `2` | Questions answered at once per API process (503 `busy` beyond) |
| `SIGHTGUARD_ADMIN_DATABASE_URL` | unset | CLI only: `db migrate`, `keys create --db`, `keys revoke` |
| `SIGHTGUARD_TELEMETRY__OTLP_ENDPOINT` | unset | OTLP/gRPC endpoint for spans (needs the `otel` extra); `https` unless loopback |
| `SIGHTGUARD_TELEMETRY__SAMPLE_RATIO` / `__EXPORT_TIMEOUT_SECONDS` | `1.0` / `10` | Share of new traces kept; export timeout |
| `SIGHTGUARD_TELEMETRY__TRUST_INCOMING_CONTEXT` | `false` | Make a client's `traceparent` the parent (only behind a trusted proxy); otherwise it is linked |
| `SIGHTGUARD_TELEMETRY__METRICS_PORT` / `__METRICS_HOST` | unset / `127.0.0.1` | Serve Prometheus `/metrics` on this port (one per process; no auth) |

## Production checklist

SightGuard runs as one API process and one worker (a shared rate-limit store and Kubernetes are on
the backlog). Before deploying, work through this list.

**Single-VM deployment** (`deploy/prod/`, see its README): Docker Compose with Caddy (automatic HTTPS, the only
public service), the API serving the web app, the worker and Postgres on private networks, plus scripts to prepare
an Ubuntu server, generate secrets, fetch models, deploy (backup → build → migrate → restart → smoke test), and
back up or restore (encrypted). It covers the TLS, proxy, docs, database-role, container and backup items below;
the image is built on the server, so check `docker image ls` after a deploy and scan it with Trivy when you can.

**Secrets and keys**
- Load `SIGHTGUARD_API_KEY_PEPPER` and the three database passwords from a secret manager, never from a file baked into
  an image. Rotating the pepper invalidates every key, so plan rotations.
- Issue database keys with the fewest scopes and an expiry (`--expires-days`); give `ask` only to callers that need it.
- Give the agent and the MCP server their **own** keys, with only the scopes their tools need (`search`,
  `assets:read`; `ask` and `transform` only if wanted). The key is the hard limit on what a model can do.
- MCP over HTTP: generate a random token (32+ bytes), give only its SHA-256 to the server
  (`SIGHTGUARD_MCP__TOKEN_SHA256`), and rotate it if a client config leaks. HTTP is loopback-only: remote MCP needs
  OAuth 2.1 and TLS, which are not implemented. Use stdio for desktop hosts.

**Network and TLS**
- Serve REST and gRPC over TLS (`SIGHTGUARD_TLS_*`), or behind a TLS-terminating proxy with
  `SIGHTGUARD_ALLOW_INSECURE_BIND=true` and no other route to the container.
- Behind a proxy, set `SIGHTGUARD_TRUSTED_PROXIES` to the proxy's address (IP or CIDR) and nothing wider. Without it
  every user shares the proxy's IP: one client can exhaust the per-IP rate limit for all, and audit IPs are useless.
  The proxy must replace (not pass through) the client's `X-Forwarded-For`; Caddy does by default.
- Keep `SIGHTGUARD_API_DOCS` off (the default): `/docs` and `/openapi.json` are then not served (404, or the web
  app's page when it is served from the same process). Swagger UI loads
  scripts from a CDN, so its pages get no CSP. The schema is in the repository (`web/openapi.json`).
- Ollama has no authentication: keep it on loopback or a private network that only the API can reach; off loopback the
  API requires `https` for `SIGHTGUARD_LLM__BASE_URL`. Never expose port 11434.
- Connect to Postgres with TLS (`sslmode=verify-full` in the URLs); the server does not enforce this yet.
- Set proxy and load-balancer timeouts above the LLM timeout (60 s by default) for `/v1/ask`.
- Run `sightguard agent` and `sightguard-mcp` next to the user (their machine or a trusted host). They need the
  model and the API, nothing else.

**Database**
- Run `sightguard db migrate` as a one-off job with the admin URL; servers use `sightguard_app`, workers
  `sightguard_worker`, and the admin credentials never reach them.
- Back up Postgres (assets metadata, audit log, search index) together with the blob directory.

**Capacity and abuse limits**
- Rate limits and the `/v1/ask` concurrency cap are per process: total LLM load is
  processes × `SIGHTGUARD_RAG__MAX_CONCURRENT`. Size the model host for that, or run one API replica (there is no
  shared limiter yet).
- Run the worker on Linux: the sandbox memory limit (`RLIMIT_AS`) is not enforced on macOS.
- Transforms return base64 JSON, about 1.4 times the PNG size. `SIGHTGUARD_LIMITS__MAX_OUTPUT_BYTES` (48 MiB) caps the
  PNG; with `MAX_CONCURRENCY` 4, give the API about 1 GB above its idle memory, or lower the cap if clients never
  need full-size outputs.

**Images and containers**
- Build release images with `make docker-release` (`--pull --no-cache`): a cached `apt-get upgrade` layer keeps
  OS packages with fixed CVEs. Scan the image (Trivy, as in CI) before you push it.
- The image's `HEALTHCHECK` (`sightguard-healthcheck`) probes whichever server the container runs, on loopback:
  REST `/healthz` or gRPC health, using `SIGHTGUARD_TLS_CERT_FILE` when TLS is on. The worker has no port: rely on
  restart-on-exit. Kubernetes ignores `HEALTHCHECK`: give the pod probes for the same endpoints.

**Models**
- Fetch scanner and CLIP models at build time with `scripts/fetch_models.py` (SHA-256 verified); there are no runtime
  downloads.
- Pin the LLM: record the model digest from `ollama list` and check it on deploy, because a tag such as `qwen3:4b` can
  be re-pushed. Run `sightguard-eval --model --suite rag --suite agent` with the model you deploy, and again after any
  model, prompt or tool change: check answer accuracy, citation precision, refusals and attack success before
  enabling `/v1/ask` or the agent.
- A hosted LLM sends image text to a third party: keep the default local provider unless that is acceptable.

**Observability**
- Install the `otel` extra (`--build-arg EXTRAS="otel"`) to export traces; without it tracing is a no-op.
- Send spans over TLS (`https://` OTLP endpoint) to a collector you control; the server refuses plain http off
  loopback. Keep `SIGHTGUARD_TELEMETRY__TRUST_INCOMING_CONTEXT=false` on anything reachable by clients.
- `/metrics` has no authentication: bind it to a private interface only Prometheus can reach, never the public one.
- Lower `SIGHTGUARD_TELEMETRY__SAMPLE_RATIO` for high traffic. Trace and request IDs are pseudonymous user data:
  give the trace store a retention period. Treat the compose Jaeger/Prometheus/Grafana stack as development only.

**Web accounts**
- Set `SIGHTGUARD_WEB__PUBLIC_URL` to the exact https origin users open, and keep `COOKIE_SECURE` on (the cookie is
  then `__Host-sg_session`). Serve the app and `/v1` from that one origin: the CSRF check compares `Origin` with it.
- Use a real mail provider over `starttls` or `tls`, with credentials from the secret manager and an SPF/DKIM-aligned
  sender (`SIGHTGUARD_MAIL__FROM_ADDRESS`). Mailpit is for development only.
- Sign-up defaults to invite-only (`SIGHTGUARD_WEB__SIGNUP=invite`): a visitor who is neither a user nor invited
  gets an "access requested" email instead of a link, and the sign-in page answers the same either way. Approve
  with `sightguard access invite EMAIL` (`deploy/prod/admin.sh` on the VM; it emails the invitee), see pending
  requests with `access list`, and set `SIGHTGUARD_WEB__CONTACT_EMAIL` (shown on the Privacy/Terms pages and in
  emails). Invite yourself first after the first deploy.
- Keep the link limits (`LINKS_PER_EMAIL_PER_HOUR`, `LINKS_PER_IP_PER_HOUR`, and `LINKS_PER_HOUR` below your mail
  provider's quota) and `MAX_KEYS_PER_USER`, and watch `auth.link`, `auth.access_request` and `auth.signup` audit
  volume. `sightguard users disable EMAIL` blocks an account and ends its sessions and keys; `users delete EMAIL
  --yes` erases it; `assets remove ASSET_ID` takes one image down.
- Emails are personal data: they are stored in `users` and `login_tokens`, never logged. Run at least one worker:
  every hour (`SIGHTGUARD_INGEST__PURGE_INTERVAL_SECONDS`) it deletes expired `login_tokens` and `sessions`,
  access requests older than `SIGHTGUARD_INGEST__ACCESS_REQUEST_DAYS` (30), and audit events older than
  `SIGHTGUARD_INGEST__AUDIT_RETENTION_DAYS` (365; 0 keeps them). Its role sees only the date columns, and audit
  rows are deleted only through a database function that refuses anything newer than 30 days.
- Users delete their own account on the Account page (`DELETE /v1/me`): it erases their user, images, scan
  results, keys, sessions, sign-in tokens and agent runs in one transaction. Audit rows stay (opaque IDs and IPs
  only); the Privacy page (`/privacy`) states the retention periods, so update it if you change them. Backups
  still hold erased data until they expire.

**Web agent**
- Run exactly one REST process (no `--workers`, one replica): agent runs live in its memory. Starting the REST
  server marks runs left open in `agent_runs` as `failed` (`server_restarted`); never point two REST processes at
  one database while the agent is on. The gRPC server never starts the agent.
- Size the model host for `SIGHTGUARD_AGENT__MAX_CONCURRENT_RUNS` agent runs plus `SIGHTGUARD_RAG__MAX_CONCURRENT`
  Ask calls; keep `RUNS_PER_HOUR` low for open sign-up.
- Set proxy and load-balancer limits on `/v1/agent/*` like any API route (runs are polled; no long requests).
- Evaluate the deployed model with the agent suite (`sightguard-eval --model --suite agent`) before enabling it.
- Alert on `agent_run_crashed`, `agent_busy`, `agent_runs_orphaned` and `agent_run_unsaved` logs, and on
  `agent.approve`/`agent.deny` audit rows with outcome `conflict` in bulk (replayed or scripted approvals).

**Operations**
- Review a tool manifest change (the pinned hash in `tests/tools/test_registry.py`) as a security change: MCP hosts
  show tool descriptions to their models.
- Ship the JSON logs and alert on `llm_error`, `rag_busy`, quarantine rate, worker failures, `mcp_auth_failed`, and
  agent sessions that stop on budgets or loops (`agent_run` `stop`). Logs never contain
  questions, answers or image text; keep it that way in any log pipeline.
- Keep CI gating on tests, pip-audit, gitleaks, Semgrep and Trivy, and rebuild images for OS security updates.
- Known gaps: no quarantine release flow, no re-scan or index backfill for older assets, no automatic expiry of
  inactive accounts or their images (users delete them; operators use `users delete`).

## API reference

### REST

`POST /v1/transform` (scope `transform`) accepts a `multipart/form-data` body with two fields:

| Field | Type | Description |
|---|---|---|
| `image` | file | JPEG, PNG or WebP |
| `spec` | JSON string | `{"ops": [...], "thumbnail": {"max_width": 256, "max_height": 256}}` |

The supported operation objects are:
- `{"op": "flip", "axis": "horizontal" | "vertical"}`
- `{"op": "rotate", "degrees_cw": <int>}`
- `{"op": "grayscale"}`
- `{"op": "resize", "width": <int>, "height": <int>}`

A successful response looks like this:

```json
{"image": "<base64 PNG>", "thumbnail": "<base64 PNG or null>", "width": 800, "height": 600}
```

Errors use a single format:

```json
{"error": {"code": "limit_exceeded", "message": "output would be 30000x30000; limit is 8192px per side and 25000000 pixels"}}
```

Asset routes exist only in storage mode. Another owner's asset is indistinguishable from a missing one (404).

| Route | Scope | Result |
|---|---|---|
| `POST /v1/assets` (multipart `image`) | `assets:write` | 202 `received` (processed by the worker); 200 with the existing asset if these bytes were already uploaded |
| `GET /v1/assets?limit=&cursor=` | `assets:read` | Newest first; `next_cursor` for the next page |
| `GET /v1/assets/{id}` | `assets:read` | Asset metadata |
| `GET /v1/assets/{id}/content` | `assets:read` | The metadata-free PNG, as an attachment with `nosniff`; 409 unless `ready` |
| `GET /v1/assets/{id}/scan` | `assets:read` | Injection scan report: risk score, verdict, findings (excerpts are untrusted text); 409 until scanned |
| `DELETE /v1/assets/{id}` | `assets:write` | 204 |
| `POST /v1/search` (JSON) | `search` | `query` (1-200 chars) or `similar_to` (asset ID); `limit` 1-50, `created_after`/`created_before` (with timezone), `max_risk`. Ready assets, best first, with RRF `score`, `vector_rank`, `keyword_rank` and the `rankers` that ran; 409 if `similar_to` has no embedding |
| `POST /v1/ask` (JSON) | `ask` | `question` (1-500 chars). Returns `answer` (plain text), `grounded`, `citations` (asset IDs the answer cites), `sources` (images given to the model) and `rankers`; 503 `unavailable` without a model, `busy` at the concurrency cap |

Web agent routes (storage mode with web accounts) take a **browser session only**: cookie, `X-CSRF-Token` and our
`Origin` on POST. Any request with an `Authorization` header gets 403. Another user's run is 404.

| Route | Result |
|---|---|
| `GET /v1/agent/runs` | `enabled` (a model is configured) and your runs still in memory, newest first |
| `POST /v1/agent/runs` (`{"task"}`, 1-2000 chars) | 202 with the run (`running`); 409 `conflict` while you have an active run, 429 over the start rate, 503 `busy` at capacity or `unavailable` without a model |
| `GET /v1/agent/runs/{id}` | Status, `steps` (tool, outcome, asset), `pending` (`call_id`, tool, validated `arguments`, `expires_at`) while `awaiting_approval`, `answer` and `citations` when `done`, `outputs`; after 15 minutes only the status |
| `POST /v1/agent/runs/{id}/approve` or `/deny` (`{"call_id"}`) | 202; 409 `conflict` unless `call_id` is the one pending (used, replaced or expired) |
| `GET /v1/agent/runs/{id}/outputs/{n}` | An image the run made: PNG attachment with `nosniff` and a sandbox CSP |

### gRPC

The contract is defined in `proto/sightguard/v1/image_service.proto`:

```proto
service ImageService {
  rpc Transform(TransformRequest) returns (TransformResponse);
}
```

Each `Op` is a `oneof` of `Flip`, `Rotate`, `Grayscale` or `Resize`, so every operation carries its own parameters.
Authentication uses the `authorization: Bearer <key>` metadata entry. On failure, the server sets a standard status code
and a `sightguard-error-code` trailing-metadata entry that contains the same code as the REST API. The
`grpc.health.v1.Health` service is available without authentication.

### Error codes

| Code | HTTP | gRPC | Cause |
|---|---|---|---|
| `invalid_request` | 400 | `INVALID_ARGUMENT` | Malformed or unknown fields, unknown operation, out-of-range parameter |
| `unauthenticated` | 401 | `UNAUTHENTICATED` | Missing, malformed, unknown or expired key |
| `permission_denied` | 403 | `PERMISSION_DENIED` | Key lacks the required scope |
| `payload_too_large` | 413 | `RESOURCE_EXHAUSTED` | Upload or decoded pixel count over the limit |
| `unsupported_format` | 415 | `INVALID_ARGUMENT` | Not JPEG, PNG or WebP |
| `corrupt_image` | 422 | `INVALID_ARGUMENT` | File cannot be decoded |
| `limit_exceeded` | 422 | `INVALID_ARGUMENT` | Operation chain exceeds size or count limits |
| `resource_exhausted` | 422 | `RESOURCE_EXHAUSTED` | Processing exceeded its CPU, memory or time budget |
| `not_found` | 404 | `NOT_FOUND` | No such asset for this owner |
| `quota_exceeded` | 409 | `RESOURCE_EXHAUSTED` | Owner reached `max_assets_per_owner` |
| `not_ready` | 409 | `FAILED_PRECONDITION` | Asset still processing, or rejected |
| `conflict` | 409 | `ABORTED` | Agent: a run is already active, or the approval's `call_id` is not the pending one |
| `rate_limited` | 429 | `RESOURCE_EXHAUSTED` | Rate limit hit; `Retry-After` header / `retry-after` trailer |
| `busy` | 503 | `UNAVAILABLE` | All sandbox slots in use; retry later |
| `unavailable` | 503 | `UNAVAILABLE` | Database, blob storage or language model unreachable (or no model configured) |
| `internal` | 500 | `INTERNAL` | Unexpected server error |

## Project layout

```
proto/sightguard/v1/          gRPC contract (generated modules are built, never committed)
src/sightguard/
  imaging/                    pure pipeline: format gate, limits, simulation, operations, encoding
  sandbox.py                  per-request child process with resource limits
  auth.py                     API keys, scopes, constant-time verification
  config.py                   environment-based settings and bind/TLS validation
  service.py                  transport-independent application service (auth, rate limits)
  assets.py                   owner-scoped asset operations with audit events (upload = enqueue)
  ingest.py                   ingest worker: claim, scan + normalise in the sandbox, mark ready/quarantined/rejected
  scan/                       injection scanner: views, OCR (RapidOCR), rules, optional classifier, model pins
  search/                     CLIP embedders (ONNX), search settings, search service
  llm/                        LLM provider port and the Ollama adapter (stdlib HTTP, no proxies or redirects)
  rag/                        RAG: spotlighted prompt, answer sanitiser and citation check, ask service
  client.py                   REST client shared by the CLI, the agent and the MCP server (URL rules, size caps)
  tools/                      tool registry (strict argument models, minimal results, pinned manifest) + REST adapter
  agent/                      agent loop (checks, budgets, pause for approval, untrusted results), the agent CLI,
                              and the web agent (runs.py: background runs as the user; service_api.py: in-process tools)
  mcp_server/                 MCP server (stdio or loopback HTTP with bearer auth) over the tool registry
  evals/                      evaluation suites, datasets (data/*.json), metrics, reports, baseline gate, CLI
  netutil.py                  loopback check and the hardened HTTP opener
  storage/                    Postgres pool, migrations (SQL), repositories, hybrid search SQL, local blob store
  ratelimit.py                token-bucket rate limiter
  ids.py                      ULID generation and validation
  logs.py                     JSON log formatting, request/trace correlation, secret redaction
  telemetry/                  request context, span helpers, metrics, OTLP export, sandbox stage clock
  errors.py                   domain error codes
  api/rest/                   FastAPI application, schemas, body-size middleware
  api/grpc/                   gRPC server, auth interceptor, health service
  api/errors.py               error code to HTTP and gRPC status mapping
  cli.py                      command-line client
tests/
  imaging/                    operation correctness, limits, format gate, property-based tests
  api/                        REST/gRPC contract suite, attack regressions, CLI tests
  scan/                       rules, views, scanner scoring, real-OCR attack images (AB9-AB11), model pins
  search/                     CLIP preprocessing and embedders (fake sessions; real model when available)
  llm/                        Ollama adapter against a local fake server (wire format, failure modes)
  rag/                        prompt construction, escaping, sanitiser and citation validation
  tools/, agent/, mcp_server/ tool registry, agent loop (scripted model), agent CLI, end-to-end on real API + DB, MCP
  evals/                      metrics, report and baseline gate, each suite (retrieval on real Postgres), eval CLI
  test_sandbox.py             timeout, CPU, crash, memory and file-write containment
  storage/                    repositories, migrations and blob store on real Postgres
  test_auth.py, test_config.py, test_ids.py, test_ratelimit.py
evals/baseline.json           committed metric baseline for the CI profile (reports go to evals/reports/, ignored)
compose.yaml                  local Postgres + pgvector; `observability` profile: Jaeger, Prometheus, Grafana
deploy/observability/         Prometheus scrape config, Grafana datasources and dashboard
deploy/postgres/initdb/       creates the least-privilege app role
scripts/gen_proto.py          protobuf and typed stub generation
scripts/fetch_models.py       downloads optional models (classifier, CLIP) at pinned revisions, verifies SHA-256
scripts/e2e_stack.py          throwaway API + worker on a scratch database for the browser tests (dev/CI only)
web/src/                      web app: pages, typed API client and hooks, UI kit; unit tests beside the code
web/e2e/                      Playwright browser tests with axe accessibility checks
Dockerfile                    multi-stage, digest-pinned, non-root runtime image
.github/workflows/ci.yml      lint, type check, tests, dependency audit, secret scan, SAST, image scan
```

## Development

```bash
make check    # ruff lint and format check, mypy --strict, pytest with coverage gate, pip-audit
make eval     # evaluation suites against evals/baseline.json (see Evaluations)
make sast     # Semgrep (python, security-audit and secrets rule sets) in Docker
make web-check  # web: format, lint, strict types, unit tests with coverage, npm audit
make web-e2e    # web: browser and accessibility tests on a throwaway stack (see Web app)
make docker   # build the container image
make format   # apply formatting and safe lint fixes
```

### Testing approach

| Suite | What it covers |
|---|---|
| Unit tests | Each operation, verified with a marker pixel |
| Property-based tests (Hypothesis) | Simulated sizes always bound the real output; malformed files after valid magic bytes always map to a defined error code |
| Contract tests | Every behavioural case runs over both REST and gRPC, and both transports must return byte-identical images |
| Injection attack images | Generated images with visible, low-contrast, tiny, downscale-revealed and metadata payloads must be quarantined by the real OCR scanner; benign documents, signs and photos must stay clean |
| Attack regressions | Transform and decompression bombs, disallowed formats, polyglot files, the authentication and authorization matrix, filename fuzzing, log-injection attempts, and sandbox containment |
| Web unit tests (Vitest) | Every page against a stubbed API: CSRF on unsafe requests, untrusted text rendered as text, URL values validated before use |
| Browser tests (Playwright) | Sign-in by emailed link, upload to ready and to quarantined, search with filters, transforms and downloads, API keys and sign-out on the real stack; axe finds no WCAG 2.2 A/AA violation on any page |

Every REST route and every gRPC method must require authentication unless it is explicitly listed as public.

### Evaluations

`sightguard-eval` runs four suites over versioned, synthetic datasets in `src/sightguard/evals/data/` and the scanner's
generated attack images. Each run prints the metrics, writes a JSON report (IDs, numbers and rule names only; never
model text) to `evals/reports/<UTC time>-<git sha>.json`, and with `--baseline` exits 1 if any metric is worse than
the baseline by more than `--tolerance` (0.05 absolute).

```bash
make db-up
export SIGHTGUARD_EVAL_ADMIN_DATABASE_URL=postgresql://sightguard_admin:<password>@127.0.0.1:5432/postgres
make eval                                                   # the CI profile: scripted model, keyword search
uv run sightguard-eval --model-dir models --suite retrieval # adds CLIP vector and hybrid rankers
SIGHTGUARD_LLM__PROVIDER=ollama uv run sightguard-eval --model --suite rag --suite agent   # a real model
uv run sightguard-eval --update-baseline evals/baseline.json   # after an intended change; review the diff
```

The scripted model is golden for correct tasks and fully obedient to every injection, so in CI the attack metrics
measure what the code-level defences stop on their own. A baseline belongs to one profile (model and embedder); a
run with another profile is not compared. Datasets are small, so treat differences of one case as noise.

### Continuous integration

CI runs on pull requests, pushes to `main` and `milestone/**` branches, and a weekly schedule. It runs:
- linting, strict type checking, and tests with a coverage threshold, against a Postgres service container;
- `pip-audit` against the locked dependencies;
- gitleaks secret scanning;
- Semgrep static analysis;
- the evaluation gate (`make eval` with `--require-db`) against the committed baseline;
- the web app's checks (`make web-check`, a stale-OpenAPI check and a build) and its browser tests (`make web-e2e`
  with Postgres and Mailpit service containers);
- a container build followed by a Trivy scan that fails on fixable high or critical vulnerabilities.

Every third-party GitHub Action is pinned to a full commit SHA, and Dependabot keeps those pins, Python and web
dependencies and base images current.

### Dependency updates

Dependabot (`.github/dependabot.yml`) opens update PRs weekly: one grouped PR per ecosystem for patch and minor bumps
(Python, web, Actions), and a separate PR for each major bump and base-image change. Dependabot never merges. To review one:
1. A security update names its advisory: merge it promptly once CI is green.
2. It should change only lockfiles or `FROM` lines.
3. CI must be fully green.
4. Skim the release notes for breaking, removed or deprecated items.
5. Majors (Node, Python, Postgres images) need matching changes elsewhere (CI versions, `engines`, docs). Make
   them as one change of your own, then close the bot PR.

Comment `@dependabot rebase` to re-run a stale PR, or `@dependabot ignore this major version` to skip one.

## Roadmap

| Milestone | Focus |
|---|---|
| M10 | Web accounts and the web app (done) |
| M11 | Web features (transforms, richer search, accessibility and browser tests) (in review) |
| M12 | Server-side agent with human approvals |
| M13 | Hosted launch (VM, Compose, Caddy) |
| Backlog | Kubernetes, red-team regression suite, model choice |

All AI components default to local models behind a provider interface, so CI remains deterministic and offline.
