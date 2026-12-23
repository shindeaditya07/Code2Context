# Single entry point for dev tasks (AGENTS.md section 2). Needs GNU make, uv, npm, docker.
.PHONY: up down migrate lint test eval-smoke rules-check build fetch-refsys mcp-inspect eval-retrieval eval eval-score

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

# Open one MCP server in the MCP Inspector: make mcp-inspect SERVER=code_index|schema|findings_store.
# Needs npx and DATABASE_URL / SNAPSHOT_STORE_PATH in the environment. Not run in CI.
SERVER ?= code_index
mcp-inspect:
	npx @modelcontextprotocol/inspector uv run python -m services.mcp.$(SERVER)

# Retrieval hit@5 on a reference system (needs make fetch-refsys, a migrated DATABASE_URL and
# adopted labels). EMBEDDER=fake is a wiring check only; the default uses the configured model, and
# a hosted one needs MAX_COST_INR. Everything is rolled back; no index is kept.
EMBEDDER ?= configured
eval-retrieval:
	uv run python -m evals.retrieval --embedder $(EMBEDDER) $(if $(MAX_COST_INR),--max-cost-inr $(MAX_COST_INR))

# Live Business Rules evaluation on a reference system (build-plan 3.7). Costs real money:
# MAX_COST_INR is required and the run stops when spend passes it. Needs make fetch-refsys, a
# migrated DATABASE_URL and the model settings in .env. Results go to evals/results/.
eval:
	@test -n "$(MAX_COST_INR)" || (echo "set MAX_COST_INR, for example make eval MAX_COST_INR=50" && exit 2)
	uv run python -m evals.agent_eval.live --max-cost-inr $(MAX_COST_INR) $(if $(RUNS),--runs $(RUNS))

# Score a finished live run with the labels as they are now. No model call, no cost.
# make eval-score DIR=evals/results/<date>-<run-id>
eval-score:
	@test -n "$(DIR)" || (echo "set DIR, for example make eval-score DIR=evals/results/2026-12-24-abc12345" && exit 2)
	uv run python -m evals.agent_eval.score $(DIR)
