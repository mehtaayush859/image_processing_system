# syntax=docker/dockerfile:1
# Base images pinned by digest (update via Dependabot).
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY proto ./proto
COPY scripts ./scripts
COPY src ./src
# Generate stubs with the dev toolchain, then install only runtime deps + the project.
RUN uv sync --frozen --only-group dev --no-install-project \
 && uv run --frozen --no-sync python scripts/gen_proto.py \
 && uv sync --frozen --no-dev --no-editable

FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS runtime
# Patch OS packages with fixed CVEs, and remove pip (not needed at runtime; its vendored
# libraries carried HIGH findings in the base image scan).
RUN apt-get update \
 && apt-get -y upgrade --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3.14/ensurepip
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin sightguard
COPY --from=builder --chown=root:root /app/.venv /app/.venv
# Inside the container the servers listen on all interfaces; exposure is controlled by the runtime
# (port publishing / NetworkPolicy). Non-loopback binds require TLS files, or an explicit
# SIGHTGUARD_ALLOW_INSECURE_BIND=true when TLS terminates elsewhere. Secrets come from the runtime.
# The sandbox uses a forkserver socket in /tmp: with --read-only, mount a tmpfs there.
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SIGHTGUARD_GRPC_BIND=0.0.0.0:50052 SIGHTGUARD_REST_HOST=0.0.0.0 SIGHTGUARD_REST_PORT=8000
USER 10001
EXPOSE 50052 8000
CMD ["sightguard-grpc"]
