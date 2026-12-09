# Single entry point for dev tasks (AGENTS.md section 2). Needs GNU make, uv, npm, docker.
.PHONY: up down lint test eval-smoke rules-check build

up:
	docker compose up --build

down:
	docker compose down

lint:
	uv run ruff check services evals scripts tests
	uv run ruff format --check services evals scripts tests
	uv run mypy services/api services/mcp evals scripts tests
	cd apps/web && npm run lint && npm run format:check

test:
	uv run pytest
	cd apps/web && npm test && npm run build

# Stubs: replaced in 1.2 (rules-check) and 1.9 (eval-smoke).
eval-smoke:
	uv run python scripts/stub_check.py eval-smoke "1.9 seeded corpora and eval harness"

rules-check:
	uv run python scripts/stub_check.py rules-check "1.2 rules lock and rule-ID check"

build:
	docker build -f services/api/Dockerfile -t legacylens-api .
	docker build -t legacylens-web apps/web
