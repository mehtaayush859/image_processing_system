.PHONY: proto lint format type test audit check docker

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
	$(UV) export --frozen --no-hashes --no-emit-project --format requirements-txt > .audit-requirements.txt
	$(UV) run --frozen pip-audit --strict -r .audit-requirements.txt
	rm -f .audit-requirements.txt

check: lint type test audit

docker:
	docker build -t sightguard:dev .
