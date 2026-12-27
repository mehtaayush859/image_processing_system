.PHONY: proto lint format type test audit sast check eval redteam redteam-full docker docker-release db-up db-down \
	openapi web-install web-check web-build web-dev web-e2e-install web-e2e mail-up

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

# Accepted, unreachable, no fix released (2026-12-22): CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) crashes Pillow's
# ImageMath divide on a crafted mode-I TIFF. SightGuard never calls ImageMath and decodes only JPEG, PNG and WebP.
# Remove the ignore when Pillow ships a fix (> 13.0.0).
AUDIT_IGNORE = --ignore-vuln CVE-2026-137940
audit:
	$(UV) export --frozen --all-extras --no-hashes --no-emit-project --format requirements-txt > .audit-requirements.txt
	$(UV) run --frozen pip-audit --strict $(AUDIT_IGNORE) -r .audit-requirements.txt
	rm -f .audit-requirements.txt

SEMGREP_IMAGE = semgrep/semgrep:1.188.0@sha256:6b9720fe4840fd9469f9189ce61a8cfa5ff6200c786e7ef5a822c3ec58f880c8
SEMGREP_ARGS = scan --config p/python --config p/security-audit --config p/secrets \
	--metrics=off --error --exclude docs --exclude '*_pb2*.py'

sast:  # Semgrep CE in Docker, read-only mount; CI runs the same args (.github/workflows/ci.yml)
	docker run --rm -v "$(CURDIR):/src:ro" -w /src $(SEMGREP_IMAGE) semgrep $(SEMGREP_ARGS)

check: lint type test audit

EVAL_ARGS ?= --baseline evals/baseline.json
eval:  # all suites, scripted model; retrieval needs SIGHTGUARD_EVAL_ADMIN_DATABASE_URL (docs: guides/development.md)
	$(UV) run --frozen sightguard-eval $(EVAL_ARGS)

# Scanner processes; about 1.4 GB of memory each with the classifier.
REDTEAM_JOBS ?= 4
redteam:  # about 60 generated attacks and benign twins, rules only; reports rates, never fails on them
	$(UV) run --frozen sightguard-redteam --jobs $(REDTEAM_JOBS)

redteam-full:  # 550 cases with the production classifier; needs models/ (scripts/fetch_models.py)
	$(UV) run --frozen sightguard-redteam --profile full --classifier --model-dir models \
		--jobs $(REDTEAM_JOBS)

docker:
	docker build -t sightguard:dev .

docker-release:  # fresh base images and OS patches: a cached apt-get upgrade layer keeps old CVEs
	docker build --pull --no-cache -t sightguard:release .

db-up:  # local Postgres + pgvector on 127.0.0.1 (needs .env: see .env.example)
	docker compose up -d --wait db

db-down:  # stop it; add -v by hand to also delete the data volume
	docker compose down

# --- web app (web/: Vite + React + TypeScript) ---

openapi: proto  # regenerate the API contract and the web client's types after changing a REST route
	$(UV) run --frozen python scripts/export_openapi.py web/openapi.json
	cd web && npm run openapi

web-install:  # exact versions from the lockfile; no install scripts run
	cd web && npm ci --ignore-scripts

web-check:  # format, lint (no raw HTML), strict types, tests with coverage, and a vulnerability audit
	cd web && npm run check && npm audit --audit-level=high

web-build:
	cd web && npm run build

web-dev:  # http://localhost:5173, proxying /v1 to the API on :8000
	cd web && npm run dev

# Browsers live inside the project (gitignored), not in the home folder.
export PLAYWRIGHT_BROWSERS_PATH ?= $(CURDIR)/web/.playwright-browsers
E2E_INSTALL_ARGS ?=

web-e2e-install:  # Chromium for the browser tests (CI adds E2E_INSTALL_ARGS=--with-deps)
	cd web && npx playwright install $(E2E_INSTALL_ARGS) chromium

web-e2e:  # browser + accessibility tests on a throwaway stack; needs the test DB URL and Mailpit
	cd web && npm run build && npm run e2e

mail-up:  # local mail catcher for sign-in links (inbox: http://127.0.0.1:8025)
	docker compose --profile mail up -d mailpit
