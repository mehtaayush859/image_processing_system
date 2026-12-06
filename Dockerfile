# syntax=docker/dockerfile:1
# Base images pinned by digest (update via Dependabot).
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS builder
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
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    # Inside the container the server must listen on all interfaces; exposure is controlled
    # by the runtime (port publishing / NetworkPolicy), not by the bind address.
    SIGHTGUARD_LEGACY_BIND=0.0.0.0:50051
USER 10001
EXPOSE 50051
CMD ["sightguard-legacy-server"]
