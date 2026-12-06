# SightGuard

**Guarding what AI models see.** It provides secure image ingestion, multimodal search, and agent tools hardened
against prompt injection.

> Status: early development (milestone M0, Foundation). Right now the repo contains the original gRPC image
> server and CLI client, repackaged, typed and tested. See `docs/` for the audit, research, architecture,
> threat model and milestone plan.

## Quick start (legacy server)

Requires Python 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --frozen          # install pinned dependencies
make proto                # generate gRPC stubs from proto/
uv run sightguard-legacy-server          # listens on 127.0.0.1:50051
uv run sightguard-legacy-client          # in another terminal; try examples/sample.jpg
```

Supported operations are flip horizontal and vertical, rotate, grayscale, resize, and thumbnail. Results are written to the
current directory as `final_processed_image.png` and `final_thumbnail.png`.

### Docker

```bash
make docker
docker run --rm --read-only --cap-drop ALL -p 127.0.0.1:50051:50051 sightguard:dev
```

## Development

```bash
make check   # ruff lint and format check, mypy --strict, pytest with coverage gate, pip-audit
```

Known bugs from the audit (B1, B2, B4) are pinned as strict `xfail` tests and fixed in milestone M1.
