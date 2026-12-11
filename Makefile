# Single entry point for dev tasks (AGENTS.md section 2). Needs GNU make, uv, npm, docker.
.PHONY: up down migrate lint test eval-smoke rules-check build fetch-refsys

up:
	docker compose up --build

down:
	docker compose down

# Separate from API startup (AGENTS.md section 4.2). Reads DATABASE_URL.
migrate:
	uv run alembic -c services/api/alembic.ini upgrade head

lint:
	uv run ruff check services evals scripts tests
	uv run ruff format --check services evals scripts tests
	uv run mypy services/api services/mcp evals scripts tests
	cd apps/web && npm run lint && npm run format:check

test:
	uv run pytest --cov=services/api/masking --cov=services/api/findings --cov=services/api/llm --cov-branch --cov-fail-under=95
	cd apps/web && npm test && npm run build

# Stub until 1.9 (eval harness).
eval-smoke:
	uv run python scripts/stub_check.py eval-smoke "1.9 seeded corpora and eval harness"

rules-check:
	uv run python scripts/check_rules_sha.py
	uv run python scripts/check_rule_ids.py

build:
	docker build -f services/api/Dockerfile -t legacylens-api .
	docker build -t legacylens-web apps/web

# Reference systems at pinned commits into evals/refsys/ (git-ignored).
fetch-refsys:
	uv run python scripts/fetch_reference_systems.py
