# Run it, use it, develop it

[← Back to the README](../README.md)

Every way to run SightGuard locally, from a single transform to the full stack with models, agents and telemetry.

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

## Development

```bash
make check    # ruff lint and format check, mypy --strict, pytest with coverage gate, pip-audit
make eval     # evaluation suites against evals/baseline.json (see [Evaluations](#evaluations))
make redteam  # generated attacks against the scanner, report only (see [Red-team harness](#red-team-harness))
make sast     # Semgrep (python, security-audit and secrets rule sets) in Docker
make web-check  # web: format, lint, strict types, unit tests with coverage, npm audit
make web-e2e    # web: browser and accessibility tests on a throwaway stack (see [Web app](#web-app))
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
uv run sightguard-eval --model-dir models --classifier --suite scanner  # the production scanner (deberta)
SIGHTGUARD_LLM__PROVIDER=ollama uv run sightguard-eval --model --suite rag --suite agent   # a real model
uv run sightguard-eval --update-baseline evals/baseline.json   # after an intended change; review the diff
```

The scripted model is golden for correct tasks and fully obedient to every injection, so in CI the attack metrics
measure what the code-level defences stop on their own. A baseline belongs to one profile (model and embedder); a
run with another profile is not compared. Datasets are small, so treat differences of one case as noise.

### Red-team harness

The evaluation gate checks a fixed set for regressions. `sightguard-redteam` looks for gaps instead: it generates
attack images (a goal and wording, plus one or two evasion tricks), scans them, and reports how many get through.
Harmless texts that look like attacks get the same tricks, so the report also shows false positives.

```bash
make redteam        # 60 cases, rules only (what CI runs)
make redteam-full   # 650 cases with the production classifier; needs models/, about 1.4 GB per process
make redteam-full REDTEAM_JOBS=2                                 # fewer scanner processes
uv run sightguard-redteam --profile full --sheet sheet.png       # draw samples only, to check they are readable
```

- **Bypass** is the share of attacks the scanner called clean. **Added** counts only attacks that are caught without
  the trick, so it shows what the trick itself contributes.
- Four of the twelve attack goals are held out. Do not tune rules on them: compare `dev` with `heldout` after a fix.
- Cases are deterministic for a given `--seed`. Reports (`evals/reports/redteam-*.json`) hold case IDs, numbers and
  rule names, never image text.
- It never fails on a rate, only on a crash. Only the full profile with the classifier describes production.

### Continuous integration

CI runs on pull requests, pushes to `main` and `milestone/**` branches, and a weekly schedule. It runs:
- linting, strict type checking, and tests with a coverage threshold, against a Postgres service container;
- `pip-audit` against the locked dependencies;
- gitleaks secret scanning;
- Semgrep static analysis;
- the evaluation gate (`make eval` with `--require-db`) against the committed baseline;
- the red-team harness (`make redteam`), report only: its rates never fail the build;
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
                              (and operator rescans of quarantined images: scan/rescan.py)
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
  redteam/                    red-team harness: attack seeds, mutators, case generator, runner, report, CLI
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
  redteam/                    mutators (payload placement, determinism), generator, rates with a scripted scanner, CLI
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
