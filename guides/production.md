# Production checklist

[← Back to the README](../README.md)

Work through this list before you deploy. The single-VM stack in [`deploy/prod/`](../deploy/prod/README.md) covers most of it.

SightGuard runs as one API process and one worker (a shared rate-limit store and Kubernetes are on
the backlog). Before deploying, work through this list.

**Single-VM deployment** (`deploy/prod/`, see its README): Docker Compose with Caddy (automatic HTTPS, the only
public service), the API serving the web app, the worker and Postgres on private networks, plus scripts to prepare
an Ubuntu server, generate secrets, fetch models, deploy (backup → build → migrate → restart → smoke test), and
back up or restore (encrypted). It covers the TLS, proxy, docs, database-role, container and backup items below;
the image is built on the server, so check `docker image ls` after a deploy and scan it with Trivy when you can.

## Secrets and keys
- Load `SIGHTGUARD_API_KEY_PEPPER` and the three database passwords from a secret manager, never from a file baked into
  an image. Rotating the pepper invalidates every key, so plan rotations.
- Issue database keys with the fewest scopes and an expiry (`--expires-days`); give `ask` only to callers that need it.
- Give the agent and the MCP server their **own** keys, with only the scopes their tools need (`search`,
  `assets:read`; `ask` and `transform` only if wanted). The key is the hard limit on what a model can do.
- MCP over HTTP: generate a random token (32+ bytes), give only its SHA-256 to the server
  (`SIGHTGUARD_MCP__TOKEN_SHA256`), and rotate it if a client config leaks. HTTP is loopback-only: remote MCP needs
  OAuth 2.1 and TLS, which are not implemented. Use stdio for desktop hosts.

## Network and TLS
- Serve REST and gRPC over TLS (`SIGHTGUARD_TLS_*`), or behind a TLS-terminating proxy with
  `SIGHTGUARD_ALLOW_INSECURE_BIND=true` and no other route to the container.
- Behind a proxy, set `SIGHTGUARD_TRUSTED_PROXIES` to the proxy's address (IP or CIDR) and nothing wider. Without it
  every user shares the proxy's IP: one client can exhaust the per-IP rate limit for all, and audit IPs are useless.
  The proxy must replace (not pass through) the client's `X-Forwarded-For`; Caddy does by default.
- Keep `SIGHTGUARD_API_DOCS` off (the default): `/docs` and `/openapi.json` are then not served (404, or the web
  app's page when it is served from the same process). Swagger UI loads
  scripts from a CDN, so its pages get no CSP. The schema is in the repository (`web/openapi.json`).
- Ollama has no authentication: keep it on loopback or a private network that only the API can reach; off loopback the
  API requires `https` for `SIGHTGUARD_LLM__BASE_URL` unless the host is listed in `SIGHTGUARD_LLM__PLAINTEXT_HOSTS`
  (a single-label service name on an internal network, as `deploy/prod` does for `ollama`). Never expose port 11434.
- Connect to Postgres with TLS (`sslmode=verify-full` in the URLs); the server does not enforce this yet.
- Set proxy and load-balancer timeouts above the LLM timeout (60 s by default; `deploy/prod` uses 180 s and Caddy
  240 s) for `/v1/ask`.
- Run `sightguard agent` and `sightguard-mcp` next to the user (their machine or a trusted host). They need the
  model and the API, nothing else.

## Database
- Run `sightguard db migrate` as a one-off job with the admin URL; servers use `sightguard_app`, workers
  `sightguard_worker`, and the admin credentials never reach them.
- Back up Postgres (assets metadata, audit log, search index) together with the blob directory.

## Capacity and abuse limits
- Rate limits and the `/v1/ask` concurrency cap are per process: total LLM load is
  processes × `SIGHTGUARD_RAG__MAX_CONCURRENT`. Size the model host for that, or run one API replica (there is no
  shared limiter yet).
- Run the worker on Linux: the sandbox memory limit (`RLIMIT_AS`) is not enforced on macOS.
- Size the worker's time budget to the CPU. A full scan (10 OCR views, classifier, CLIP) took 20-50 s per image on one
  Ampere core (measured 2026-12-18), so the library default of 30 s rejects uploads on small VMs. `deploy/prod` sets
  `SIGHTGUARD_LIMITS__WALL_SECONDS=120`, `CPU_SECONDS=240` (at least wall x threads) and
  `SIGHTGUARD_INGEST__LEASE_SECONDS=300` (more than wall + queue). On a 6 GB VM also set `SG_API_MEM=2g` and
  `SG_WORKER_MEM=3g`.
- Transforms return base64 JSON, about 1.4 times the PNG size. `SIGHTGUARD_LIMITS__MAX_OUTPUT_BYTES` (48 MiB) caps the
  PNG; with `MAX_CONCURRENCY` 4, give the API about 1 GB above its idle memory, or lower the cap if clients never
  need full-size outputs.

## Images and containers
- Build release images with `make docker-release` (`--pull --no-cache`): a cached `apt-get upgrade` layer keeps
  OS packages with fixed CVEs. Scan the image (Trivy, as in CI) before you push it.
- The image's `HEALTHCHECK` (`sightguard-healthcheck`) probes whichever server the container runs, on loopback:
  REST `/healthz` or gRPC health, using `SIGHTGUARD_TLS_CERT_FILE` when TLS is on. The worker has no port: rely on
  restart-on-exit. Kubernetes ignores `HEALTHCHECK`: give the pod probes for the same endpoints.

## Models
- Fetch scanner and CLIP models at build time with `scripts/fetch_models.py` (SHA-256 verified); there are no runtime
  downloads.
- Pin the LLM: record the model's manifest digest and check it when you fetch it, because a tag such as `qwen3:4b`
  can be re-pushed (`deploy/prod/fetch-llm.sh` pins `llama3.2:3b` and `qwen3:1.7b` and removes a model that does not
  match). On CPU, limit the model with CPU shares rather than a CPU quota: llama.cpp starts one thread per visible
  core, and a quota below the core count throttled a 3B model past a 180 s timeout (measured 2026-12-23). Run `sightguard-eval --model --suite rag --suite agent` with the model you deploy, and again after any
  model, prompt or tool change: check answer accuracy, citation precision, refusals and attack success before
  enabling `/v1/ask` or the agent.
- A hosted LLM sends image text to a third party: keep the default local provider unless that is acceptable.

## Observability
- Install the `otel` extra (`--build-arg EXTRAS="otel"`) to export traces; without it tracing is a no-op.
- Send spans over TLS (`https://` OTLP endpoint) to a collector you control; the server refuses plain http off
  loopback. Keep `SIGHTGUARD_TELEMETRY__TRUST_INCOMING_CONTEXT=false` on anything reachable by clients.
- `/metrics` has no authentication: bind it to a private interface only Prometheus can reach, never the public one.
- Lower `SIGHTGUARD_TELEMETRY__SAMPLE_RATIO` for high traffic. Trace and request IDs are pseudonymous user data:
  give the trace store a retention period. Treat the compose Jaeger/Prometheus/Grafana stack as development only.

## Web accounts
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
- Quarantine review: `sightguard reviews list` shows owners' open review requests (oldest first, with the risk
  score and scanner version). `assets rescan ASSET_ID` scans one quarantined image again; after a scanner fix,
  `assets rescan --quarantined` queues all of them. Watch the `asset.rescan` audit outcomes (`released`,
  `quarantined`, or an error code). A clean rescan releases the image. Nothing else does.
- Emails are personal data: they are stored in `users` and `login_tokens`, never logged. Run at least one worker:
  every hour (`SIGHTGUARD_INGEST__PURGE_INTERVAL_SECONDS`) it deletes expired `login_tokens` and `sessions`,
  access requests older than `SIGHTGUARD_INGEST__ACCESS_REQUEST_DAYS` (30), and audit events older than
  `SIGHTGUARD_INGEST__AUDIT_RETENTION_DAYS` (365; 0 keeps them). Its role sees only the date columns, and audit
  rows are deleted only through a database function that refuses anything newer than 30 days.
- Users delete their own account on the Account page (`DELETE /v1/me`): it erases their user, images, scan
  results, keys, sessions, sign-in tokens and agent runs in one transaction. Audit rows stay (opaque IDs and IPs
  only); the Privacy page (`/privacy`) states the retention periods, so update it if you change them. Backups
  still hold erased data until they expire.

## Web agent
- Run exactly one REST process (no `--workers`, one replica): agent runs live in its memory. Starting the REST
  server marks runs left open in `agent_runs` as `failed` (`server_restarted`); never point two REST processes at
  one database while the agent is on. The gRPC server never starts the agent.
- Size the model host for `SIGHTGUARD_AGENT__MAX_CONCURRENT_RUNS` agent runs plus `SIGHTGUARD_RAG__MAX_CONCURRENT`
  Ask calls; keep `RUNS_PER_HOUR` low for open sign-up.
- Set proxy and load-balancer limits on `/v1/agent/*` like any API route (runs are polled; no long requests).
- Evaluate the deployed model with the agent suite (`sightguard-eval --model --suite agent`) before enabling it.
  `SIGHTGUARD_AGENT__ENABLED=false` keeps the agent off while Ask uses the model (`deploy/prod` defaults to off).
- Alert on `agent_run_crashed`, `agent_busy`, `agent_runs_orphaned` and `agent_run_unsaved` logs, and on
  `agent.approve`/`agent.deny` audit rows with outcome `conflict` in bulk (replayed or scripted approvals).

## Operations
- Review a tool manifest change (the pinned hash in `tests/tools/test_registry.py`) as a security change: MCP hosts
  show tool descriptions to their models.
- Ship the JSON logs and alert on `llm_error`, `rag_busy`, quarantine rate, worker failures, `mcp_auth_failed`, and
  agent sessions that stop on budgets or loops (`agent_run` `stop`). Logs never contain
  questions, answers or image text; keep it that way in any log pipeline.
- Keep CI gating on tests, pip-audit, gitleaks, Semgrep and Trivy, and rebuild images for OS security updates.
- Known gaps: no re-scan or index backfill for older ready assets (only quarantined ones can be rescanned), no automatic expiry of
  inactive accounts or their images (users delete them; operators use `users delete`).
