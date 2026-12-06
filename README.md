# SightGuard

**Guarding what AI models see.** SightGuard provides secure image ingestion, multimodal search, and agent tools hardened
against prompt injection.

> Status: milestone M1 (hardened core). The API offers authenticated image transforms over **gRPC and REST** on one
> shared core. Search, the injection scanner and agent/MCP tools come in later milestones.

## What M1 does

Transforms are flip, rotate (positive = clockwise), grayscale and resize, with an optional thumbnail. Every input is
treated as hostile:

| Layer | Control |
|---|---|
| Boundary | API key (`Authorization: Bearer sg_…`) with scopes, checked before the body is parsed. Byte cap enforced before buffering. Strict schemas that reject unknown fields. |
| Format gate | Magic bytes decide the format. Only JPEG, PNG and WebP reach Pillow (`formats=`). |
| Cheap-first limits | Pixel count checked from the header. The op chain is **simulated** before any pixel work, so a 1×1 → 30000² "transform bomb" is rejected with 422 in under 0.2 s. |
| Sandbox | Each request decodes in a fresh child process with CPU, memory (Linux) and file-write rlimits and a wall-clock kill. Concurrency is capped. |
| Output | Re-encoded PNG with metadata (EXIF/GPS, ICC) stripped. Errors use stable codes and never leak library messages. |
| Transport | Binds to loopback by default. Any other bind address requires TLS. One-line JSON logs that cannot be forged. |

## Quick start

Requires Python 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --frozen && make proto
export SIGHTGUARD_API_KEY_PEPPER="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run sightguard keys create --scope transform      # prints {"key": ..., "record": ...}
export SIGHTGUARD_API_KEYS='[<record JSON>]'          # server stores only the HMAC record
export SIGHTGUARD_API_KEY='<key>'                     # client side

uv run sightguard-grpc &                              # 127.0.0.1:50052
uv run sightguard transform examples/sample.jpg -o out.png --op rotate:90 --op grayscale --thumbnail 128x128

uv run sightguard-rest &                              # http://127.0.0.1:8000/docs
curl -H "Authorization: Bearer $SIGHTGUARD_API_KEY" -F image=@examples/sample.jpg \
     -F 'spec={"ops":[{"op":"flip","axis":"horizontal"}],"thumbnail":{}}' http://127.0.0.1:8000/v1/transform
```

All configuration is through environment variables. See `.env.example`.

### Docker

```bash
make docker
docker run --rm --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  -e SIGHTGUARD_API_KEY_PEPPER -e SIGHTGUARD_API_KEYS -e SIGHTGUARD_ALLOW_INSECURE_BIND=true \
  -p 127.0.0.1:50052:50052 sightguard:dev
```

Inside the container the server listens on all interfaces. Provide `SIGHTGUARD_TLS_CERT_FILE` and
`SIGHTGUARD_TLS_KEY_FILE`, or opt out explicitly as shown when TLS terminates elsewhere.

## Development

```bash
make check   # ruff, mypy --strict, pytest (coverage gate), pip-audit
make sast    # Semgrep CE (Docker)
```

The test suite includes attack regressions: transform and decompression bombs, disallowed formats, polyglots, an
auth matrix, filename fuzzing and log injection. A contract suite runs every case over both REST and gRPC.
The original two-file gRPC server and interactive client were retired in M1; every operation they offered is
available through the v1 API and the `sightguard` CLI (rotate left/right = `rotate:-90` / `rotate:90`).
