# Single entry point for dev tasks (AGENTS.md section 2). Needs GNU make, uv, npm, docker.
.PHONY: up down migrate lint test eval-smoke rules-check build fetch-refsys mcp-inspect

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

# No model calls. Seeded corpora and masking fixtures (spec section 19).
eval-smoke:
	uv run python -m evals.runner

rules-check:
	uv run python scripts/check_rules_sha.py
	uv run python scripts/check_rule_ids.py

build:
	docker build -f services/api/Dockerfile -t legacylens-api .
	docker build -t legacylens-web apps/web

# Reference systems at pinned commits into evals/refsys/ (git-ignored).
fetch-refsys:
	uv run python scripts/fetch_reference_systems.py

# Open one MCP server in the MCP Inspector: make mcp-inspect SERVER=code_index|schema.
# Needs npx and DATABASE_URL / SNAPSHOT_STORE_PATH in the environment. Not run in CI.
SERVER ?= code_index
mcp-inspect:
	npx @modelcontextprotocol/inspector uv run python -m services.mcp.$(SERVER)
