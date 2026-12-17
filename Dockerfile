# syntax=docker/dockerfile:1
# Base images pinned by digest (update via Dependabot).
# The web app: built once, served as static files by the REST process (SIGHTGUARD_WEB__STATIC_DIR).
FROM node:26-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json web/.npmrc ./
RUN npm ci --ignore-scripts --no-audit
COPY web ./
RUN npm run build

FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY proto ./proto
COPY scripts ./scripts
COPY src ./src
# Optional extras, space-separated: e.g. --build-arg EXTRAS="classifier search" for the deberta
# classifier and CLIP text queries. Model files are not baked in: fetch them with
# scripts/fetch_models.py and mount SIGHTGUARD_SCAN__MODEL_DIR / SIGHTGUARD_SEARCH__MODEL_DIR.
ARG EXTRAS=""
# Generate stubs with the dev toolchain, then install only runtime deps + the project.
RUN uv sync --frozen --only-group dev --no-install-project \
 && uv run --frozen --no-sync python scripts/gen_proto.py \
 && uv sync --frozen --no-dev --no-editable $(for e in $EXTRAS; do printf -- '--extra %s ' "$e"; done)

FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS runtime
# Patch OS packages with fixed CVEs, and remove pip (not needed at runtime; its vendored
# libraries carried HIGH findings in the base image scan).
RUN apt-get update \
 && apt-get -y upgrade --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3.14/ensurepip
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin sightguard
COPY --from=builder --chown=root:root /app/.venv /app/.venv
COPY --from=web --chown=root:root /web/dist /app/web
# Inside the container the servers listen on all interfaces; exposure is controlled by the runtime
# (port publishing / NetworkPolicy). Non-loopback binds require TLS files, or an explicit
# SIGHTGUARD_ALLOW_INSECURE_BIND=true when TLS terminates elsewhere. Secrets come from the runtime.
# The sandbox uses a forkserver socket in /tmp: with --read-only, mount a tmpfs there.
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SIGHTGUARD_GRPC_BIND=0.0.0.0:50052 SIGHTGUARD_REST_HOST=0.0.0.0 SIGHTGUARD_REST_PORT=8000 \
    SIGHTGUARD_WEB__STATIC_DIR=/app/web
USER 10001
EXPOSE 50052 8000
# Probes whichever server this container runs (REST /healthz, gRPC health), on loopback.
# The start period covers loading the search model.
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD ["sightguard-healthcheck"]
CMD ["sightguard-grpc"]
