# Configuration

[← Back to the README](../README.md)

Every setting is an environment variable with the `SIGHTGUARD_` prefix. Copy `.env.example` to start.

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
| `SIGHTGUARD_SEARCH__MIN_SIMILARITY` | `0.26` | Cosine similarity a text query's image match needs (keyword matches and "find similar" are not floored); raise it for fewer, closer matches |
| `SIGHTGUARD_SEARCH__STATEMENT_TIMEOUT_MS` | `2000` | Per-search database time budget (503 `busy` when exceeded) |
| `SIGHTGUARD_AGENT__ENABLED` | `true` | REST: run the web agent when a model is configured; `false` keeps the model for Ask only |
| `SIGHTGUARD_AGENT__MAX_STEPS` / `__MAX_TOOL_CALLS` | `8` / `12` | Agent: model calls and tool calls per session |
| `SIGHTGUARD_AGENT__MAX_TOKENS` / `__WALL_SECONDS` | `40000` / `120` | Agent: tokens (prompt + output, summed over steps) and wall time per session |
| `SIGHTGUARD_MCP__HOST` / `__PORT` | `127.0.0.1` / `8765` | MCP HTTP transport; the host must be loopback |
| `SIGHTGUARD_MCP__TOKEN_SHA256` | unset | MCP HTTP: SHA-256 (hex) of the bearer token; required for `--transport http` |
| `SIGHTGUARD_LLM__PROVIDER` / `__MODEL` | `none` / `qwen3:4b` | API: `ollama` enables `POST /v1/ask` with this model |
| `SIGHTGUARD_LLM__BASE_URL` | `http://127.0.0.1:11434` | Ollama URL; plain http only to a loopback host or one in `__PLAINTEXT_HOSTS` |
| `SIGHTGUARD_LLM__PLAINTEXT_HOSTS` | `[]` | JSON list of up to 4 single-label service names (e.g. `["ollama"]`) reachable over plain http on a private network |
| `SIGHTGUARD_LLM__TIMEOUT_SECONDS` / `__MAX_OUTPUT_TOKENS` / `__CONTEXT_TOKENS` | `60` / `512` / `8192` | Per-call budgets |
| `SIGHTGUARD_RAG__TOP_K` / `__MAX_SOURCE_CHARS` / `__MAX_CONTEXT_CHARS` | `5` / `1500` / `6000` | Images retrieved and how much of their text reaches the model |
| `SIGHTGUARD_RAG__MAX_CONCURRENT` | `2` | Questions answered at once per API process (503 `busy` beyond) |
| `SIGHTGUARD_ADMIN_DATABASE_URL` | unset | CLI only: `db migrate`, `keys create --db`, `keys revoke` |
| `SIGHTGUARD_TELEMETRY__OTLP_ENDPOINT` | unset | OTLP/gRPC endpoint for spans (needs the `otel` extra); `https` unless loopback |
| `SIGHTGUARD_TELEMETRY__SAMPLE_RATIO` / `__EXPORT_TIMEOUT_SECONDS` | `1.0` / `10` | Share of new traces kept; export timeout |
| `SIGHTGUARD_TELEMETRY__TRUST_INCOMING_CONTEXT` | `false` | Make a client's `traceparent` the parent (only behind a trusted proxy); otherwise it is linked |
| `SIGHTGUARD_TELEMETRY__METRICS_PORT` / `__METRICS_HOST` | unset / `127.0.0.1` | Serve Prometheus `/metrics` on this port (one per process; no auth) |
