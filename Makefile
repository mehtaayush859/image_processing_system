.PHONY: proto lint format type test audit sast check docker db-up db-down

UV ?= uv

proto:
	$(UV) run --frozen python scripts/gen_proto.py

lint:
	$(UV) run --frozen ruff check .
	$(UV) run --frozen ruff format --check .

format:
	$(UV) run --frozen ruff format .
	$(UV) run --frozen ruff check --fix .

type: proto
	$(UV) run --frozen mypy

test: proto
	$(UV) run --frozen pytest --cov --cov-report=term-missing --cov-fail-under=85

audit:
	$(UV) export --frozen --all-extras --no-hashes --no-emit-project --format requirements-txt > .audit-requirements.txt
	$(UV) run --frozen pip-audit --strict -r .audit-requirements.txt
	rm -f .audit-requirements.txt

SEMGREP_IMAGE = semgrep/semgrep:1.188.0@sha256:6b9720fe4840fd9469f9189ce61a8cfa5ff6200c786e7ef5a822c3ec58f880c8
SEMGREP_ARGS = scan --config p/python --config p/security-audit --config p/secrets \
	--metrics=off --error --exclude docs --exclude '*_pb2*.py'

sast:  # Semgrep CE in Docker, read-only mount; CI runs the same args (.github/workflows/ci.yml)
	docker run --rm -v "$(CURDIR):/src:ro" -w /src $(SEMGREP_IMAGE) semgrep $(SEMGREP_ARGS)

check: lint type test audit

docker:
	docker build -t sightguard:dev .

db-up:  # local Postgres + pgvector on 127.0.0.1 (needs .env: see .env.example)
	docker compose up -d --wait db

db-down:  # stop it; add -v by hand to also delete the data volume
	docker compose down
