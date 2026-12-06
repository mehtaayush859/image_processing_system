# Platform / DevSecOps stack research — SightGuard

Date: 2026-12-05. Scope: toolchain, gRPC+REST, jobs, observability, CI security, containers/K8s, free hosting, CI minutes.
Method: versions and upload dates come from the PyPI JSON API (`https://pypi.org/pypi/<pkg>/json`) and the GitHub
Releases API (`https://api.github.com/repos/<owner>/<repo>/releases/latest`), both queried 2026-12-05. Free-tier
limits come from the vendors' official pages (listed per section). **UNVERIFIED** = not confirmed on an official page
during this pass. Prices and limits change often, so re-check them before any decision that involves money.

---

## 1. Python toolchain

| Tool | Latest | Released | License | Notes |
|---|---|---|---|---|
| uv | 0.13.13 | 2026-12-04 | MIT OR Apache-2.0 | Lockfile (`uv.lock`), Python install, `uv sync --frozen` in CI/Docker |
| ruff | 0.17.6 | 2026-11-19 | MIT | Lint and format in one tool; replaces flake8/isort/black |
| mypy | 2.4.1 | 2026-10-28 | MIT | `--strict`; plugin ecosystem (pydantic plugin) |
| pyright | 1.1.414 | 2026-09-10 (PyPI) / 2026-09-09 (GH) | MIT | Faster, stricter inference; PyPI wrapper downloads Node |
| pytest | 9.2.0 | 2026-10-27 | MIT | |
| hypothesis | 6.170.29 | 2026-12-05 | MPL-2.0 | Property tests for image parsers and validators (high value for security) |
| pytest-cov | 7.1.0 | 2026-03-21 | MIT | |
| pre-commit | 4.7.0 | 2026-10-12 | MIT | Needs Python >=3.11 |

**mypy vs pyright:** both are fine in strict mode. **Recommendation: mypy --strict in CI** (pure-Python, no Node, has
the pydantic plugin, more familiar to reviewers). Optionally run pyright via the editor (Pylance) only. Don't gate CI
on both, because that doubles the triage work for a solo dev.

**Python versions** (status from https://peps.python.org/api/release-cycle.json, releases from
https://www.python.org/api/v2/downloads/release/, both accessed 2026-12-05):

| Version | Latest patch (date) | Status | EOL |
|---|---|---|---|
| 3.15 | 3.15.2 (2026-10-25) | bugfix | 2031-10 |
| 3.14 | 3.14.10 (2026-10-25) | bugfix | 2030-10 |
| 3.13 | 3.13.18 (2026-10-25) | security-only | 2029-10 |
| 3.12 | 3.12.16 (2026-10-25) | security-only | 2028-10 |
| 3.10 | — | end-of-life | 2026-10-01 |

**Wheel availability** (filenames in the latest release on PyPI, 2026-12-05; mac = macOS arm64, la = manylinux aarch64, lx = manylinux x86_64):

| Package (version) | cp312 | cp313 | cp314 | cp315 |
|---|---|---|---|---|
| grpcio / grpcio-tools 1.86.0 (2026-11-30) | mac(universal2), la, lx | same | same | same |
| pillow 13.0.0 (2026-10-16) | mac, la, lx | same | same | same |
| onnxruntime 1.32.0 (2026-11-13) | mac, la, lx | same | same | **none** |
| torch 2.15.0 (2026-10-28) | mac, la, lx | same | same | same |

Note: pillow 13, onnxruntime 1.32, torch 2.15 and fastapi all require Python >=3.11.

**Recommendation: Python 3.14.** Every key dependency ships cp314 wheels for both Mac arm64 and Linux
(amd64 and arm64). 3.14 is in bugfix status and is supported until 2030-10. 3.15 is out because onnxruntime has no
cp315 wheels. 3.13 is the fallback only if you pick the distroless base image, which ships Debian's Python 3.13 (§6).
Pin the version in `.python-version` and `requires-python = ">=3.14,<3.15"`.

---

## 2. gRPC + REST together

| Option | Version (date) | License | Fit |
|---|---|---|---|
| grpcio + FastAPI in **one process** (grpc.aio server + uvicorn on one asyncio loop) | grpcio 1.86.0 (2026-11-30); fastapi 0.165.2 (2026-12-05); pydantic 2.14.4 (2026-11-19) | Apache-2.0 / MIT / MIT | One deployable unit and a shared service layer. Downside: shared failure domain, and the shutdown/lifecycle code is fiddlier |
| grpcio and FastAPI as **two processes/containers**, same image, different entrypoints | same | same | Clean separation, independent scaling, and natural in K8s (2 Deployments). Slightly more compose/K8s YAML |
| grpc-gateway (Go reverse proxy from proto annotations) | v2.34.0 (2026-11-17) | BSD-3-Clause | Adds a Go toolchain and binary. REST shape is tied to the proto. Overkill here |
| Connect (connect-python) | 0.9.0 (2026-03-19), pre-1.0 | Apache-2.0 (PyPI); repo shows NOASSERTION | Serves gRPC + gRPC-Web + Connect/JSON from one handler. Young, and its last release was 9 months ago. Not a fit for "keep the existing grpcio API" |
| Codegen: grpcio-tools | 1.86.0 (2026-11-30) | Apache-2.0 | Already used. Pin it in dev deps and generate in CI to check for drift |
| Codegen/lint: buf CLI | v1.76.0 (2026-12-03) | Apache-2.0 (UNVERIFIED for CLI repo; check) | `buf lint` + `buf breaking` are valuable for API-contract security reviews. Can call protoc plugins locally |
| grpcio-health-checking / grpcio-reflection | 1.86.0 (2026-11-30) | Apache-2.0 | Health = standard `grpc.health.v1`, which K8s gRPC probes use. Reflection: **dev only**, since it exposes the schema |

TLS/mTLS: grpcio supports `grpc.ssl_server_credentials(..., require_client_auth=True)` for mTLS
(https://grpc.github.io/grpc/python/grpc.html, accessed 2026-12-05; API recalled, page not re-read this pass, UNVERIFIED).
For REST, terminate TLS at a reverse proxy/ingress locally. On hosted platforms the edge provides TLS.

**Recommendation:** one image with two entrypoints (`sightguard grpc`, `sightguard api`) and a shared, typed service
layer. Run both together in compose and as separate Deployments in K8s. FastAPI + Pydantic v2 for REST. Codegen with
grpcio-tools pinned via uv, plus `buf lint`/`buf breaking` in CI. Enable health checking, and turn reflection on only
via an env flag. Do mTLS for gRPC as a milestone with locally generated certs (no cert files in git).

---

## 3. Background jobs

| Option | Version (date) | License | Broker | Fit for tiny free deploy |
|---|---|---|---|---|
| In-process asyncio worker + DB "jobs" table | n/a | n/a | SQLite/Postgres | Zero extra infra. Fine for a demo. You hand-roll retries and locking |
| Procrastinate | 3.12.0 (2026-11-19) | MIT | **Postgres only** (LISTEN/NOTIFY, `SELECT … FOR UPDATE SKIP LOCKED`) | No Redis needed. Async-native. Retries, scheduling, locks. Best match if Postgres is chosen |
| arq | 0.28.0 (2026-04-16) | MIT | Redis | Async and small, but adds Redis |
| RQ | 3.0.1 (2026-11-28) | BSD-2-Clause | Redis | Simple and sync. Adds Redis |
| Dramatiq | 2.2.1 (2026-09-02) | **LGPL-3.0** (GitHub) | Redis/RabbitMQ | Solid, but LGPL and a broker |
| Celery | 5.7.0 (2026-11-05) | BSD-3-Clause | Redis/RabbitMQ | Heavy for a solo project |

**Recommendation:** define a small `JobQueue` protocol. Default implementation: **Procrastinate on Postgres**
(compose/K8s). Fallback: an in-process worker on SQLite for the single-container free demo. No Redis, which keeps it
to one stateful dependency.

**Isolated Pillow decoding:** run decode/transform in a child process (`multiprocessing` "spawn"
context or `concurrent.futures.ProcessPoolExecutor(max_tasks_per_child=1)`) with a hard timeout. Kill on timeout.
Also set `Image.MAX_IMAGE_PIXELS` and check the header dimensions before decoding.
- Linux: `resource.setrlimit(RLIMIT_AS / RLIMIT_CPU / RLIMIT_FSIZE / RLIMIT_NOFILE)` in the child initializer works
  (https://docs.python.org/3/library/resource.html, accessed 2026-12-05).
- macOS: `RLIMIT_AS`/`RLIMIT_DATA` are widely reported as not enforced or rejected by the kernel (**UNVERIFIED** on an
  Apple page). Treat macOS limits as best-effort, write tests that skip the memory-limit assertion on Darwin, and
  rely on container limits (cgroups via Docker/K8s `resources.limits`) as the real enforcement layer.
- Defense in depth: seccomp RuntimeDefault, non-root, read-only rootfs in the container (§6).

---

## 4. Observability

| Component | Version (date) | License | Notes |
|---|---|---|---|
| opentelemetry-api / -sdk | 1.46.1 (2026-12-04) | Apache-2.0 | Stable traces/metrics. Logs signal status: check before relying on it (UNVERIFIED) |
| opentelemetry-instrumentation-grpc / -fastapi | 0.67b1 (2026-12-04) | Apache-2.0 | Still **beta** (`b` suffix). Pin exactly, matching the SDK release train |
| structlog | 26.1.0 (2026-06-06) | MIT OR Apache-2.0 | JSON logs with trace_id/span_id injected |
| prometheus-client | 0.26.0 (2026-07-24) | Apache-2.0 AND BSD-2-Clause | Or export metrics via OTLP only. Pick one path |
| OTel Collector (contrib releases) | v0.166.0 (2026-11-24) | Apache-2.0 | Single fan-out point |
| Jaeger | v2.23.0 (2026-11-05) | Apache-2.0 | v2 is built on the OTel Collector. Simplest local trace UI |
| Prometheus | v3.16.0 (2026-11-05) | Apache-2.0 | |
| Grafana | v13.3.2 (2026-11-24) | AGPL-3.0 (UNVERIFIED this pass) | Fine for local use |

Local: docker compose with `otel-collector` → Jaeger (traces) + Prometheus (metrics) + Grafana. A lighter option is
the all-in-one `grafana/otel-lgtm` image (exists; current tag and license UNVERIFIED).

**Grafana Cloud Free** (https://grafana.com/pricing/, accessed 2026-12-05): 10k active metric series/month, 50 GB
logs, 50 GB traces, 50 GB profiles per month, 14-day retention, 3 active users, no credit card.

**Recommendation:** use the OTel SDK with OTLP export everywhere (vendor-neutral) and structlog JSON with trace context.
Metrics via OTel (skip prometheus-client unless you want the `/metrics` pull pattern for K8s, which is a valid resume
signal). Local compose: Collector + Jaeger + Prometheus + Grafana. Optionally point the Collector at Grafana Cloud Free.

---

## 5. CI security tooling

| Tool | Version (date) | License | Free for public repos | Role |
|---|---|---|---|---|
| pip-audit | 2.10.1 (2026-06-10) | Apache-2.0 | yes (OSS CLI) | Python dependency CVEs (PyPI advisory DB / OSV) |
| OSV-Scanner | v2.7.1 (2026-11-09) | Apache-2.0 | yes | Lockfile + container scanning. Overlaps pip-audit |
| bandit | 1.9.4 (2026-02-25) | Apache-2.0 | yes | Python SAST. Ruff's `S` rules re-implement many of its checks |
| Semgrep CE | 1.188.0 (2026-12-02) | LGPL-2.1 engine; registry rules under "Semgrep Rules License" (NOASSERTION on GitHub; restricts reuse in competing products, UNVERIFIED wording) | yes | Custom rules (e.g. ban `pickle`, `Image.open` outside sandbox) |
| GitHub CodeQL | bundle v2.27.6 (2026-11-24) | CodeQL CLI has its own terms; queries MIT | Code scanning is free on public repos; private requires a "GitHub Code Security" license (https://docs.github.com/en/code-security/code-scanning/introduction-to-code-scanning/about-code-scanning, accessed 2026-12-05; public-repo wording not explicit on that page) | Deep SAST, SARIF in the Security tab |
| gitleaks | v8.30.1 (2026-03-21) | MIT | CLI yes. The gitleaks-action needs a license key for org accounts (UNVERIFIED); run the CLI directly | Secret scanning (also enable GitHub push protection) |
| Trivy | v0.77.0 (2026-12-01) | Apache-2.0 | yes | Image/fs/IaC/K8s manifest scanning, SBOM |
| Syft / Grype | v1.57.2 (2026-11-16) / v0.122.1 (2026-11-18) | Apache-2.0 | yes | SBOM (SPDX/CycloneDX) + SBOM-based vuln scan |
| OpenSSF Scorecard | v5.7.0 (2026-11-19) | Apache-2.0 | yes | Repo hygiene score + badge |
| Dependabot | n/a | GitHub service | free (UNVERIFIED this pass) | Version + security updates for uv, Actions, Docker |
| pre-commit | 4.7.0 (2026-10-12) | MIT | yes | Local gate: ruff, mypy, gitleaks, uv lock check |

**Recommendation (non-redundant set):** pre-commit (ruff incl. `S` rules, mypy, gitleaks) → CI: pytest+cov, pip-audit,
Semgrep CE with custom rules, CodeQL, Trivy (image + K8s manifests, `--exit-code 1 --severity HIGH,CRITICAL`), Syft SBOM
attached to releases, Scorecard, Dependabot. Skip bandit (ruff `S` covers most of it), Grype and OSV-Scanner (they
overlap Trivy/pip-audit). Pin every Action by commit SHA and set `permissions: contents: read` by default.

---

## 6. Containers & Kubernetes

**Base images**
- `gcr.io/distroless/python3-debian13` (tags latest/nonroot/debug; amd64/arm64): no shell, ships **Python 3.13**. Pair
  with `python:3.13-slim-trixie` as the builder (https://github.com/GoogleContainerTools/distroless/blob/main/python3/README.md,
  accessed 2026-12-05). License Apache-2.0. Con: locks you to Debian's Python version.
- `python:3.14-slim-<debian>` (official Docker image; exact current tag UNVERIFIED): has a shell and apt, so a bigger
  attack surface, but matches the chosen Python. Harden it with a non-root UID, no build tools in the final stage,
  and `uv sync --frozen --no-dev`.
- **Recommendation:** multi-stage, `uv` builder → `python:3.14-slim` runtime as non-root UID 10001, read-only rootfs,
  and Trivy-gated. Mention distroless as a measured alternative (show the image size and CVE count diff as an
  experiment, not a claim).

**Local K8s** (all Apache-2.0 except k3d MIT)

| Tool | Version (date) | Fit |
|---|---|---|
| kind | v0.33.0 (2026-08-26) | The standard for CI (runs in GitHub Actions with Docker). Built-in NetworkPolicy since v0.24.0 via kube-network-policies (kind release notes) |
| k3d (k3s in Docker) | v5.9.0 (2026-06-02) | Light and fast locally, built-in Traefik/LB. Fewer CI examples |
| minikube | v1.39.0 (2026-09-02) | Heavier. Addons are convenient |

On Mac, kind nodes run inside Docker Desktop's VM, so node IPs are unreachable from the host. Use `extraPortMappings`
or port-forward (https://kind.sigs.k8s.io/docs/user/known-issues/, accessed 2026-12-05).

**Packaging:** Helm v4.3.2 (2026-11-13, Apache-2.0) vs Kustomize v5.8.3 (2026-10-08, Apache-2.0; built into kubectl).
**Recommendation: Kustomize** (base + overlays `kind`/`demo`). It is plain YAML that is easy to review and to scan with
Trivy. A Helm chart is optional later, if you want "Helm" on the resume.

**Security basics:** label namespaces `pod-security.kubernetes.io/enforce=restricted`. Restricted requires
runAsNonRoot, `allowPrivilegeEscalation: false`, drop ALL capabilities, seccomp RuntimeDefault/Localhost, and
restricted volume types. `readOnlyRootFilesystem` is **not** required by Restricted, but set it anyway (emptyDir for
/tmp) (https://kubernetes.io/docs/concepts/security/pod-security-standards/, accessed 2026-12-05; list summarised,
page partially read). Default-deny NetworkPolicy plus explicit allows (api→db, worker→db, egress only to model
host). Set resource requests/limits, `automountServiceAccountToken: false`, and a dedicated ServiceAccount.

**Free managed K8s?**
- **Oracle OKE:** basic clusters have no control-plane fee per the Oracle pricing page as summarised by search
  (https://www.oracle.com/cloud/cloud-native/kubernetes-engine/pricing/ returned 403 to the fetcher; **UNVERIFIED**).
  Enhanced clusters are billed per cluster-hour (amount UNVERIFIED). Always Free Ampere A1: **1,500 OCPU-hours and
  9,000 GB-hours/month ≈ 2 OCPU + 12 GB**. Also 2× AMD E2.1.Micro (1 GB each), 200 GB block storage, 10 TB/month
  egress. Idle instances can be reclaimed: over 7 days, 95th-percentile CPU, network and (A1) memory all below 20%
  (https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm, accessed 2026-12-05).
  Whether A1 managed node pools in a basic cluster stay fully $0 is **UNVERIFIED**, and so is the card requirement at
  signup. Load balancers and A1 capacity availability are common gotchas (UNVERIFIED).
- **GKE:** the free tier credit covers the cluster fee for one Autopilot or zonal Standard cluster per month, but not
  compute. Needs a billing account (https://docs.cloud.google.com/free/docs/free-cloud-features, accessed 2026-12-05).
  **Not free in practice.**
- Simplest $0 path with real K8s: **k3s on an Oracle Always Free A1 VM** (2 OCPU/12 GB) is self-managed but runs
  continuously, subject to the idle-reclaim rule and the UNVERIFIED card requirement.

---

## 7. Free hosting for a demo container

| Platform | Free resources | Idle behaviour | Card required? | Source (accessed 2026-12-05) |
|---|---|---|---|---|
| Hugging Face Spaces | CPU Basic 2 vCPU / 16 GB RAM / 50 GB non-persistent disk, $0/hr. **But creating Docker/Gradio Spaces now requires a paid plan (PRO).** Free accounts get static Spaces and up to 2 ZeroGPU Gradio Spaces | Sleeps when unused | n/a (PRO is paid; price not checked) | https://huggingface.co/docs/hub/spaces-overview |
| Render | Free web service: 0.1 CPU, 512 MB. 750 instance-hours/month per workspace | Spins down after 15 min without inbound traffic, ~1 min cold start | Not stated. Overage with no card suspends free services | https://render.com/docs/free |
| Render Postgres free | 1 GB, one per workspace, **expires after 30 days** (14-day grace) | — | — | same |
| Fly.io | Free plan: $1 credit without a card. With a card: $5/month of usage, max 3 Machines. shared-cpu-1x 256 MB = $2.19/mo, 1 GB = $6.70/mo | Machines can auto-stop (config) | $5/mo needs a card | https://docs.fly.io/about/pricing |
| Google Cloud Run | Per month: 2M requests, 180,000 vCPU-s, 360,000 GB-s, 1 GB egress (North America), request-based billing | Scales to zero | Billing account required. Free Trial ($300/90 days) needs a card | https://docs.cloud.google.com/free/docs/free-cloud-features |
| Koyeb | 1 Free Instance per org: 512 MB, 0.1 vCPU, 2 GB SSD, Frankfurt or Washington DC, web service only, no volumes | Scales to zero after 1 h without traffic | Not stated | https://www.koyeb.com/docs/reference/instances |
| Railway | Free plan: $5 usage/month, per service ≤1 vCPU/0.5 GB, 1 project/3 services. Trial: 30 days, $5 one-time, 1 GB RAM | Free services sleep after 5–10 min without outbound traffic. Trial services don't sleep | No | https://docs.railway.com/reference/pricing/free-trial |
| Oracle Always Free VM | A1: 2 OCPU/12 GB total; 2× E2.1.Micro 1 GB | Idle reclamation (7-day rule above) | UNVERIFIED | Oracle doc above |

**Takeaway:** the ~1–2 GB RAM goal rules out Render, Koyeb and Railway Free (512 MB) for anything that loads an ONNX
model. Hugging Face Docker Spaces are no longer free. **Cloud Run** (scale-to-zero, set memory to 1–2 GiB, stays $0
at demo traffic, but needs a billing account; set a budget alert) and **Oracle A1** (12 GB, truly always-on, more ops
work) are the two credible free choices. Cloud Run is a request-driven service, so run the background worker in the
same container or use Cloud Run jobs (not checked). gRPC on Cloud Run is supported over HTTP/2 (UNVERIFIED this pass).

---

## 8. GitHub Actions (public repo)

- Standard GitHub-hosted runners are **free and unlimited for public repos**. Public-repo specs: Linux x64 4 CPU /
  16 GB RAM / 14 GB SSD. `ubuntu-24.04-arm` is also free for public repos with the same spec
  (https://docs.github.com/en/actions/reference/runners/github-hosted-runners, accessed 2026-12-05).
- Limits: 6 h per job, 35 days per workflow run, 20 concurrent jobs on Free (max 5 macOS)
  (https://docs.github.com/en/actions/reference/limits, accessed 2026-12-05).
- Free plan storage: 500 MB artifacts/Packages, 10 GB cache per repo. Private repos: $12/month included compute.
  Larger runners are billed even for public repos
  (https://docs.github.com/en/billing/concepts/product-billing/github-actions, accessed 2026-12-05).
- A 4 CPU/16 GB runner comfortably fits a kind cluster for an e2e smoke test (expectation, not measured).

---

## Recommended platform stack

| Area | Choice |
|---|---|
| Python | 3.14 (EOL 2030-10); all key wheels available |
| Packaging | uv 0.13.x with committed `uv.lock` |
| Lint/format/type | ruff (incl. `S` rules) + mypy --strict |
| Tests | pytest + hypothesis + pytest-cov |
| APIs | grpcio (existing) + FastAPI/Pydantic v2; one image, two entrypoints; health + env-gated reflection; mTLS milestone |
| Proto tooling | grpcio-tools codegen + buf lint/breaking |
| Jobs | `JobQueue` interface: Procrastinate (Postgres) by default, in-process worker on SQLite for the single-container demo |
| Image sandbox | Spawned child process with timeout + setrlimit (Linux) + container cgroup limits |
| Observability | OTel SDK → Collector → Jaeger/Prometheus/Grafana (compose); optional Grafana Cloud Free |
| Logging | structlog JSON with trace ids |
| CI security | pre-commit, pip-audit, Semgrep CE, CodeQL, gitleaks, Trivy, Syft SBOM, Scorecard, Dependabot; SHA-pinned Actions |
| Container | Multi-stage uv → python:3.14-slim, non-root, read-only rootfs |
| Local/CI K8s | kind + Kustomize; PSS restricted namespace; default-deny NetworkPolicy; kind e2e job in Actions |
| Demo hosting | Cloud Run (billing account + budget alert) or k3s on Oracle A1 |
| CI | GitHub Actions on a public repo (free standard runners) |

## Honest note on Kubernetes

For a single-developer service with one API image, one worker and one database, K8s adds **little runtime value**.
Docker compose or one Cloud Run service covers the real needs, and K8s adds control-plane complexity, more YAML and more
attack surface. Its real value here is **as an engineering and security exercise**: writing manifests that pass PSS
"restricted", default-deny NetworkPolicies, non-root/read-only pods, probes using gRPC health, resource limits, Trivy
misconfig scanning of manifests, and an e2e test in CI. Those are concrete, reviewable artifacts that security-engineering
interviewers care about.

**Cheapest credible demo ($0):** Kustomize manifests in the repo + a GitHub Actions job that creates a kind cluster,
applies the `restricted` namespace, deploys, runs a smoke test over gRPC and REST, and verifies that a NetworkPolicy
blocks a forbidden connection. Add `trivy config` on the manifests. Record the run (badge + README asciinema/screenshots).
Keep the always-on public demo on Cloud Run or a plain Oracle VM. Only stand up k3s/OKE on Oracle A1 if you want a
live cluster, and accept the UNVERIFIED terms noted in §6.
