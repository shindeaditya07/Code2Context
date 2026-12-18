# Reverse Engineering App: Build Plan

**Version:** 1.0 (2026-12-07)
**Spec reference:** `spec.md` v1.0
**Status:** Active. This document schedules and explains the build. The spec and `business-rules.md` are the source of truth for behaviour; this document explains rationale and order of work.

---

## Overview

The RE App is built in six phases. Each phase has a clear deliverable and a `make` target that validates it. No phase begins until CI passes for the previous phase. The finding validators, the seeded bad-findings corpus and the evaluation harness are built in Phase 1 and 3, before any agent is written.

**Core principle:** build the thing that can tell you if you are right before building the thing you want to be right. The validators, the evidence check, the masker and the ground-truth labels come before the agents that will be measured by them.

**Estimate:** about 10 weeks, assuming Claude Code writes most of the implementation and you review it (an estimate, not a commitment). Labelling ground truth is your time, not the agent's, and is not included: plan 12 to 16 hours for the small reference system.

---

## Repository Layout

```
reverse_engineering_app/
├── apps/
│   └── web/                  # React + TypeScript review UI
│       ├── src/
│       │   ├── components/   # Findings table, evidence viewer, review dialog
│       │   ├── pages/        # Runs, snapshots, run detail, findings, metrics, audit, login
│       │   ├── api/          # Generated types (openapi-typescript), client
│       │   └── hooks/        # TanStack Query hooks
│       ├── package.json
│       └── tsconfig.json
├── services/
│   ├── api/                  # FastAPI backend
│   │   ├── alembic/          # Database migrations
│   │   ├── agents/           # One folder per agent: runner, output schema, VERSION
│   │   ├── prompts/          # Versioned prompt files: prompts/<agent>/<semver>.md (hashed)
│   │   ├── findings/         # Validators V1-V11, evidence check, ID matching, review state machine
│   │   ├── ingest/           # Snapshot ingest, exclusions, language detection
│   │   ├── indexing/         # Chunking, embeddings, hybrid search
│   │   ├── masking/          # Secret masker
│   │   ├── orchestrator/     # Waves, budgets, run report, coverage
│   │   ├── jobs/             # DB-backed job table worker and sweepers
│   │   ├── render/           # JSON, Markdown, Mermaid artifacts
│   │   ├── llm/              # LLMClient interface, providers, FakeLLMClient
│   │   ├── auth/             # Owner authentication, CSRF
│   │   ├── models/           # Pydantic models (match docs/data-contract.md)
│   │   ├── settings.py       # Typed Settings (pydantic-settings)
│   │   └── main.py           # FastAPI app, lifespan, health endpoints
│   └── mcp/                  # MCP servers: code_index.py, schema.py, findings_store.py
├── evals/
│   ├── datasets/             # bad_findings.jsonl, good_findings.jsonl, retrieval/, <system>/ground_truth.jsonl
│   ├── labels/               # Match files (finding to ground-truth rule)
│   ├── runner.py             # Eval runner (no live model calls in CI)
│   ├── refsys/               # Reference systems fetched at pinned commits (git-ignored)
│   └── results/              # One directory per run: YYYY-MM-DD-<run-id>/
├── tests/
│   └── fixtures/             # Tiny synthetic snapshots, injection fixture, recorded agent outputs
├── docs/
│   ├── business-rules.md     # Highest authority (locked by SHA-256)
│   ├── spec.md
│   ├── data-contract.md
│   ├── mcp-tool-contracts.md
│   ├── build-plan.md         # This file
│   ├── reference-systems.md
│   ├── branching-and-environments.md
│   ├── runbook.md            # Operations: what can go wrong and how to fix it
│   ├── open-questions.md
│   └── adr/
│       ├── 0001-concurrency.md
│       ├── 0002-job-runner.md
│       ├── 0003-llm-provider.md
│       ├── 0004-embeddings.md
│       └── 0005-mcp-boundary.md
├── scripts/                  # check_rules_sha.py, check_rule_ids.py, fetch_reference_systems.py, owner_hash.py
├── .rules_lock               # SHA-256 and version of business-rules.md
├── .github/workflows/        # ci.yml, staging.yml, nonprod.yml, release.yml
├── docker-compose.yml        # db, api, web (MCP servers run as child processes of api)
├── docker-compose.staging.yml
├── docker-compose.prod.yml
├── Makefile                  # Single entry point for all dev tasks
├── AGENTS.md
├── CLAUDE.md
├── .env.example              # Complete, commented list of all env vars
└── README.md
```

---

## Makefile Targets

| Target | What it does |
|---|---|
| `make up` | `docker compose up`: full local stack |
| `make down` | Stop and remove containers |
| `make migrate` | Run Alembic migrations (separate from startup) |
| `make seed` | Load the tiny synthetic fixture snapshot and recorded outputs |
| `make lint` | ruff + mypy (backend), eslint + prettier (frontend) |
| `make test` | Unit, contract and pipeline tests (no live model or network) |
| `make eval-smoke` | Smoke eval on recorded fixtures (CI-safe, no live model) |
| `make eval MAX_COST_INR=100` | Live eval on a reference system; real money, bounded by the limit |
| `make eval-retrieval MAX_COST_INR=5` | Retrieval recall with the real embedding model |
| `make resilience` | DB stop and start, API kill mid-run |
| `make rules-check` | Verify `business-rules.md` SHA lock and that cited rule IDs exist and enforced rules have tests |
| `make generate-types` / `make check-types` | Regenerate or verify the committed OpenAPI types |
| `make mcp-inspect SERVER=code_index` | Run one MCP server under the MCP Inspector |
| `make fetch-refsys` | Fetch reference systems at pinned commits into `evals/refsys/` |
| `make owner-hash` | Generate the Argon2id hash for `OWNER_PASSWORD_HASH` |
| `make build` | Build all Docker images |
| `make audit` | `pip-audit` + `npm audit` |
| `make deploy-staging` / `make deploy-prod` | Push to staging or production (production needs a tag and approval) |

---

## Phase 1: Foundation, Contracts and Reference Systems

**Duration:** Week 1
**Validation:** `make lint && make test && make eval-smoke && make rules-check`

### Goal

Build everything that lets you measure whether the system is correct before building the analysis pipeline.

### Deliverables

**1.1 Repository structure**
- Create the layout above. Initialise Python with `uv`, pin dependencies in `uv.lock`. Initialise Node with `npm`, pin `package-lock.json`.
- `docker-compose.yml` brings up `db` (PostgreSQL + `pgvector`), `api` (stub), `web` (stub).
- `.env.example` with every variable documented. Pre-commit: ruff, mypy (changed files), eslint, prettier, detect-secrets.
- `.gitattributes` with `* text=auto eol=lf`.

**1.2 Data contract and rules lock**
- `docs/data-contract.md` and the matching Pydantic models.
- `.rules_lock`, `scripts/check_rules_sha.py`, `scripts/check_rule_ids.py`, `make rules-check`, and the `rules-check` CI job.
- A pytest marker `rule("BR-P-01")` that tests use to declare the rules they enforce.

**1.3 Database schema**
- Alembic migration `0001_initial` for every entity in `spec.md` section 4: snapshots, files, chunks, runs, agent runs, tool call log, findings, evidence, reviews, model calls, masking events, conflicts, audit log, jobs. Database-level constraints (foreign keys, enum checks, `NOT NULL`, append-only audit log).
- `settings.py` fails fast on missing required variables.

**1.4 Secret masker**
- `mask_text(text) -> (masked, events)`; patterns plus entropy detection; synthetic secrets fixture.
- Target: 100% of seeded fixture secrets masked; events carry type and count, never the value. At least 95% branch coverage.

**1.5 Snapshot ingest**
- Local path, archive and git reference; read-only store; checksum; language detection; exclusions with reasons (`data-contract.md` File).
- Writing into a stored snapshot raises an error; the same input twice gives the same checksum.

**1.6 LLM client interface**
- `LLMClient` with `chat(messages, tools, response_schema)` and `embed(texts)`; a provider adapter (record the choice in `docs/adr/0003-llm-provider.md`); `FakeLLMClient` replaying recorded outputs; prompt files hashed; per-call recording of model, prompt version, tokens, latency and INR cost; price schedule in config.
- Circuit breaker and bounded retries (transient errors only).

**1.7 Reference systems and ground truth**
- Choose the small and large reference systems (`reference-systems.md`), pin them by commit, and write `scripts/fetch_reference_systems.py`.
- Label the small system's ground truth (`evals/datasets/<system>/ground_truth.jsonl`). This is the critical path; start it now and finish it before Phase 3 ends.

**1.8 Eval harness skeleton**
- `evals/datasets/bad_findings.jsonl` (30+ seeded violations of V1 to V11, each tagged with its expected check) and `good_findings.jsonl` (20+).
- `evals/runner.py` with `FakeLLMClient`; `make eval-smoke` wired up; CI job `eval-smoke`.

**Rationale for phase ordering:** the harness exists before any analysis code, so every change from Phase 2 onward is measurable.

---

## Phase 2: Indexing and Read-Only MCP Servers

**Duration:** Weeks 2 to 3
**Validation:** `make lint && make test && make eval-smoke && make eval-retrieval`

### Goal

Agents can read the snapshot, and only read it, through tools that mask secrets and log what they return.

### Deliverables

**2.1 Chunking**
- tree-sitter Java chunker (class and method), window fallback for other files, `sqlglot` for DDL. For every chunk, re-reading its line range from the file reproduces the chunk text exactly (golden tests).

**2.2 Embeddings and index**
- `Embedder` interface with a local and a hosted implementation (`docs/adr/0004-embeddings.md`); a fake embedder for tests. Per-snapshot indexes in `pgvector` plus full-text vectors.

**2.3 Hybrid search**
- Keyword plus embedding with reciprocal rank fusion.

**2.4 `code-index` MCP server**
- `list_files`, `search_code`, `get_file`, `get_symbol`, `grep_code` per `mcp-tool-contracts.md`; masking as the last step; `tool_call_log` writes; contract tests over stdio.
- A seeded secret never appears in any tool result.

**2.5 `schema` MCP server**
- `list_tables`, `get_table`, `list_relationships` (declared versus implied), `list_objects`. Never returns row data.

**2.6 Retrieval evaluation**
- 20 questions on the small system; `make eval-retrieval` reports hit@5 for the fake and the real embedder. Target at least 80%, or the shortfall and its cause are written in `docs/open-questions.md`.

---

## Phase 3: Findings Store and the First Agent

**Duration:** Weeks 3 to 5
**Validation:** `make lint && make test && make eval-smoke && make eval MAX_COST_INR=100` (small system)

### Goal

Findings cannot enter the system unless they obey the rules, and one agent (Business Rules) is measured against ground truth.

### Deliverables

**3.1 Validators V1 to V11**
- `services/api/findings/validators.py`, each check an independently testable named function; at least 95% branch coverage on `findings/`.
- Every seeded bad finding is rejected with its expected check; no good finding is rejected.
- V11 calls the deterministic DDL extractor built in 2.5 (OQ-11). A V8 row (supplied `status`) is added to `bad_findings.jsonl` (OQ-10).

**3.2 Evidence verification and IDs**
- `verify_ref` (file exists, range inside file, hash matches); match-then-mint IDs. Running the same fixture findings twice keeps every ID.

**3.3 `findings-store` MCP server**
- `create_finding`, `list_findings`, `get_finding`. No review or write-status tool.

**3.4 Review service**
- State machine, overlay storage, Reviewer-only transitions, rejection requires a reason. A plain module used by the API.
- No code path overwrites an original finding row.

**3.5 Agent runtime**
- MCP client sessions, hidden-argument injection, per-agent tool allowlist, `max_turns`, retry on `E_RULE_VIOLATION`, delimited tool results. An agent cannot call a tool outside its allowlist.

**3.6 Business Rules agent**
- Prompt `prompts/business_rules/0.1.0.md`; payload (condition, action, outcome); coverage statement.

**3.7 Agent evaluation**
- Match findings to ground truth (automatic proposal, human confirmation), label findings accepted or rejected, compute precision and recall with Wilson intervals, write `evals/results/...`.
- `make eval` requires `--max-cost-inr`; a provider failure makes the run invalid (same rules as `evals.md` in ReplyDesk).

**3.8 Baseline and iteration**
- Run on the small system; record the baseline; improve chunking and prompt; commit the report. The precision target is met or the gap is explained.

---

## Phase 4: Job Runner, Orchestrator and Remaining Agents

**Duration:** Weeks 5 to 7
**Validation:** `make lint && make test && make eval-smoke`; live run on both reference systems

### Goal

All five agents run end to end inside a restart-safe job system with budgets and a run report.

### Deliverables

**4.1 DB-backed job runner**
- `jobs` table worker (`SELECT ... FOR UPDATE SKIP LOCKED`), startup and periodic sweepers, idempotent stages, failed jobs visible with a reason (`docs/adr/0002-job-runner.md`).

**4.2 Database Discovery agent**
- Uses the `schema` server. Declared versus implied relationships; no sample data.

**4.3 Integration agent**
- Direction, protocol, data, config location, state (active, disabled, commented out).

**4.4 Orchestrator**
- Waves, concurrency cap, budgets checked before every model call, failure isolation (dependents Incomplete).
- A test injects a failing agent; a test with a tiny budget stops with partial results and says so.

**4.5 Run report and coverage**
- From `tool_call_log`; excluded inputs with reasons; masking counts; budget outcome.

**4.6 Architecture agent**
- Reads Database Discovery and Integration findings. No pattern label without a basis.

**4.7 Full KT agent**
- References other agents' findings; lists top unknowns; includes coverage numbers.

**4.8 Large-system run**
- Run all agents on the large reference system; record cost, time and coverage; set budget defaults from the result. Revise the scale target in `spec.md` section 16 if needed.

---

## Phase 5: API, Authentication and Review UI

**Duration:** Weeks 7 to 9
**Validation:** `make lint && make test && make eval-smoke`; manual review of one full run from the owner seat

### Goal

The owner can start a run, read the artifacts, and take findings from Candidate to Verified without touching the database.

### Deliverables

**5.1 Health endpoints**
- `/healthz` (liveness, never touches the database) and `/readyz` (database, `pgvector`, migrations at head, rules lock version matches `business-rules.md`).

**5.2 Owner authentication**
- One owner from environment variables, Argon2id, cookie sessions (`rd_access`-style access and refresh cookies, CSRF cookie), CSRF middleware, brute-force protection, `TRUSTED_PROXY_HOPS`.

**5.3 API**
- Endpoints in `spec.md` section 14; Reviewer-only review route; typed domain exceptions mapped in one place; request size limits.

**5.4 Artifact renderer**
- JSON and Markdown with front matter; Mermaid from stored data; headline warning when more than 50% of findings are Guessing; AI-produced notice; verification status beside every cited finding.

**5.5 API types**
- `openapi-typescript`; `make generate-types`, `make check-types`; TanStack Query client; session cookies and CSRF header injected in one place.

**5.6 Runs and snapshots UI**
- Snapshot list and ingest; start a run; run detail with run report, coverage and exclusions. Loading, empty, error and "server waking up" states.

**5.7 Findings and review UI**
- Findings table with filters (agent, status, confidence, flags); finding detail with an evidence viewer that shows the cited source lines; review dialog (reject requires a reason); original and overlay shown side by side.

**5.8 Metrics and audit views**
- Section 18 metrics with a date range and CSV export; audit timeline per run or finding.

**5.9 Security headers and accessibility**
- CSP and the standard headers on the web app and the API; skip link, page titles, focus management in dialogs; `axe-core` tests per page.

---

## Phase 6: Hardening, Full Evaluation and Release

**Duration:** Weeks 9 to 10
**Validation:** `make lint && make test && make eval && make resilience && make rules-check`; deploy to staging; external uptime monitor active

### Goal

Prove correctness on both reference systems, prove resilience, and release.

### Deliverables

**6.1 Full evaluation**
- `make eval` on both systems; report precision and recall with Wilson intervals, evidence validity, ID stability, run-to-run variance (three runs), cost and time; committed under `evals/results/`.
- `bad_findings.jsonl` grown to 100+.

**6.2 Resilience test**
- `make resilience`: start the stack, `/readyz` 200; stop the database, `/readyz` 503 and `/healthz` 200; start it, `/readyz` recovers without restarting the API; kill the API mid-run, restart, the sweeper re-queues, no duplicate findings, the run reaches a terminal state.

**6.3 Re-check job**
- Changed evidence returns a finding to Candidate with `evidence_changed`; a missing file lowers confidence one level (BR-HR-05, BR-CF-04).

**6.4 Retention and deletion**
- Configurable retention; a daily sweep job; deleting a snapshot removes every derived row and artifact (BR-SEC-05).

**6.5 No-egress mode**
- `EGRESS_MODE=none` with a local embedder and local LLM provider; refusing to start with a hosted provider; a test with outbound network blocked.

**6.6 Regression gate**
- CI job runs the small-system evaluation when `prompts/**`, agent `VERSION` files, tool descriptions or model configuration change; fails if precision drops more than 3 points or evidence validity is below 100% (BR-QA-03).

**6.7 Prompt-injection fixtures**
- The injection fixture snapshot must not change any agent's tool calls or produce findings that obey the planted instructions.

**6.8 CI/CD and release**
- Finalise `ci.yml`, `staging.yml`, `nonprod.yml`, `release.yml`; production images; synthetic check (ingest the tiny fixture, start a run, expect a terminal state); uptime monitor documented.

**6.9 Documentation**
- README, `docs/runbook.md`, ADRs 0001 to 0005, per-feature docs (auth, API, ingestion, evals) as built; known limitations stated honestly.

---

## CI/CD Pipeline Detail

### GitHub Actions: `ci.yml` (every PR)

```yaml
jobs:
  lint-backend:
    - ruff check services/ evals/ scripts/
    - ruff format --check services/ evals/ scripts/
    - mypy services/api services/mcp evals/
  lint-frontend:
    - eslint apps/web/src
    - prettier --check apps/web/src
  secret-scan:
    - detect-secrets scan (fail on new secrets)
  test-backend:
    - spin up PostgreSQL with pgvector (service container)
    - alembic upgrade head
    - pytest services/ --cov=services/api/findings --cov=services/api/masking --cov-fail-under=95
  test-frontend:
    - npm test (vitest, includes axe-core)
    - npm run build (type check + bundle)
  api-types:
    - make check-types (fail if generated types are stale)
  migration-check:
    - alembic upgrade head from empty; downgrade -1 and upgrade head again
  dependency-audit:
    - pip-audit --fail-on-vulnerable
    - npm audit --audit-level=high
  rules-check:
    - python scripts/check_rules_sha.py
    - python scripts/check_rule_ids.py
  eval-smoke:
    - make eval-smoke (fake client, recorded fixtures)
    - fail if any seeded bad finding is accepted, any good finding rejected,
      any seeded secret unmasked, or ID stability below the floor
  container-build:
    - docker build services/api
    - docker build apps/web
```

### `staging.yml` (merge to `develop`)

- All CI jobs; push images tagged `develop-<sha>`; call the Render staging deploy hook; run `make eval-smoke` and the synthetic check against staging; notify on failure.

### `nonprod.yml` (push to `release/*` or manual)

- Same as staging against the non-prod services.

### `release.yml` (push of a `v*` tag)

- Require CI green on the tagged commit; build production images tagged with the version; push; call the production deploy hook; run the synthetic check; notify.

---

## Deployment Architecture

```
[Cloudflare / reverse proxy]
  ├── /     → [Static frontend (CDN)]
  └── /api  → [FastAPI API service (Render / Docker)]
                ├── MCP servers (stdio child processes: code_index, schema, findings_store)
                ├── [PostgreSQL + pgvector (managed)]
                └── [Read-only snapshot store (persistent disk)]

[External uptime monitor] → /readyz (email alert on 503)
[GitHub Actions]          → CI, staging, non-prod, release
```

**Environment variables** govern all differences between local, CI, staging, non-prod and production. See `.env.example`.

**Secrets** live only in environment variables or a secrets manager. Never in code, never in the image.

**Multi-stage Docker builds:** `builder` installs dependencies; `runtime` is lean, runs as non-root, has no dev tools, uses pinned base tags. The snapshot store is a mounted volume, never part of the image.

**Code egress:** hosted environments analyse open-source reference systems only. Proprietary code must not be sent to a hosted provider unless its data-handling terms allow it (BR-SEC-03), or the no-egress mode is in use.

---

## Risk Register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| No ground truth, so precision and recall cannot be measured | High | Critical | Label the small system in Phase 1; sample the large one; report recall as an estimate |
| Agents hallucinate evidence | Medium | Critical | Evidence verified on every write (V7); seeded bad-findings corpus; reject, never patch |
| Prompt injection in the target's comments | Medium | High | Delimited data blocks; no write, shell or network tools; validator and review as backstops; injection fixture |
| Retrieval misses relevant code, so recall is low | Medium | High | Hybrid search; symbol tools; deterministic tools for whole-system agents; measured hit@5; coverage stated |
| Cost blow-up on large systems | Medium | High | Per-run and per-agent budgets; stop with partial results; content-hash caching later |
| Source code sent to a hosted provider against a customer's terms | Medium | Critical | Hosted environments use open-source targets only; no-egress mode; provider allowlist |
| LLM provider outage or rate limit | Medium | High | Circuit breaker; failed agent run with reason; invalid-run rule for evals |
| DB connection drops | Medium | High | `pool_pre_ping`, `pool_recycle`; `make resilience` |
| Scope creep to 16 agents | High | High | Five agents in v1; backlog list is explicit |
| Rules document edited without a version bump | Low | High | SHA-256 lock; `make rules-check` in CI |
| Poor chunking on non-Java or legacy languages | Medium | Medium | v1 limited to Java and SQL; window fallback; language added only with its own reference system |
| Windows toolchain issues (tree-sitter builds, long paths) | Medium | Medium | Prefer wheels; `core.longpaths`; fall back to WSL2 and note it in an ADR |

---

## Open Items at Build Start

1. Confirm the LLM provider and model, and its data-handling terms; record in `docs/adr/0003-llm-provider.md` before Phase 1.6.
2. Choose and pin the two reference systems (Phase 1.7).
3. Confirm the v1 language scope (Java and SQL) and the maximum target size.
4. Choose the embedding model, including a local one for the no-egress mode (`docs/adr/0004-embeddings.md`).
5. Confirm staging and production hosting targets (Render recommended) and whether any proprietary code will ever be analysed there.
6. Confirm who holds the Reviewer role in v1 (assumed: the owner).
