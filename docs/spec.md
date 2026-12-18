# Reverse Engineering App: Evidence-Based Legacy System Analysis

**Spec version:** 1.0 (2026-12-07)
**Status:** Source of truth for the project's behaviour. Any request that contradicts this file must be flagged, not silently obeyed. `business-rules.md` outranks it.
**Rules reference:** `business-rules.md` Draft v0.1. A lock file holds its SHA-256; CI validates it (section 15).

---

## 1. Overview

The Reverse Engineering App ("RE App") analyses legacy or undocumented software systems (source code, configuration, database schemas, batch definitions) and produces structured, evidence-backed artifacts so a developer can work safely on a system they have never seen. Specialised analysis agents read a frozen, read-only snapshot through MCP servers. A findings store rejects any claim that breaks the business rules: no evidence, an unsupported confidence level, or an evidence reference that does not exist. A human Reviewer confirms, corrects or rejects findings. The tool is advisory and never modernizes anything itself.

## 2. Context and Problem

Developers inherit systems with no documentation, departed authors and unclear business logic. Reading everything takes weeks, and an LLM asked "what does this system do?" produces fluent text with no way to check it. The problem is not generating understanding; it is making every claim checkable and every gap visible.

Given a system snapshot, the tool must:
- Find what is in it (components, data, integrations, rules)
- State each finding with its evidence and an honest confidence level
- Say what it could not determine, and what input would resolve it
- Let a human confirm or reject each finding, without overwriting the original

## 3. Goal

A pipeline that analyses a snapshot, produces traceable findings and artifacts, and measures its own precision and recall against reference systems. A human reviews every finding before it counts as Verified.

## 4. Design Decision: Deterministic First, Agents Where Interpretation Is Needed

Agents (tool-calling loops) are the core of this product, unlike a pure pipeline. The rule that carries over is: **whatever code can determine, code determines.** An LLM only interprets.

| Step | Type | Notes |
|---|---|---|
| Snapshot ingest | Function | Copies input to a read-only store, detects languages, excludes binary, generated, minified and vendored files with reasons. |
| Secret masking | Function | Runs inside every MCP tool, before any text leaves a server. |
| Chunking and indexing | Function | tree-sitter chunks, `sqlglot` for DDL, embeddings, full-text vectors. |
| Schema extraction | Function | Tables, columns, declared foreign keys. No LLM. |
| Code search and reads | MCP tools | `code-index` server. |
| Analysis | **LLM agents** (tool-calling loops) | Five agents in v1 (section 9). |
| Finding validation | Deterministic validator | Checks V1 to V11; the authority on whether a finding is stored. |
| Evidence verification | Function | Every evidence reference is opened and hashed on every write. |
| Orchestration | Deterministic job runner | Waves, budgets, failure isolation. |
| Review | Owner action | Candidate, Under Review, Verified, Rejected, Needs Evidence. |
| Rendering | Function | JSON, Markdown and Mermaid from stored data. |
| Metrics and audit log | Function | Append-only. |

## 5. Scope

### In Scope (v1)

- Snapshot ingest from a local path, archive or git reference; exclusions listed with reasons
- Secret masking before any model call, log line or artifact
- Indexing and hybrid search; MCP servers `code-index`, `schema`, `findings-store`
- Five agents: Database Discovery, Integration, Business Rules, Architecture, Full KT
- Finding validation (V1 to V11), stable finding IDs, evidence verification
- Review workflow with overlays; Reviewer-only verification
- Artifact rendering (JSON, Markdown with front matter, Mermaid), conflict display
- Owner authentication; review UI; metrics page; audit log view
- Labeled evaluation harness against two reference systems
- Re-check of findings on a new snapshot
- Retention and deletion; no-egress deployment mode

### Out of Scope (v1)

- Modernizing the target: rewriting, migrating, refactoring or generating replacement code
- Writing to, deploying or modifying the target system
- Runtime or dynamic analysis of production systems
- The other 11 agents (Sequence Diagram, Testing Strategy, Edge Cases, Legacy and Batch Inventory, User Flow, Modernization Advisor, Tech Debt, Deployment and CI/CD, Documentation, Code Guide, Git History)
- Languages other than Java and SQL (COBOL, .NET, PL/SQL are v2)
- Multi-tenancy and multiple human roles (the data model carries `project_id`; the UI has one owner)
- Fetching code from external systems without explicit configuration

## 6. Users

- **Owner (primary):** starts runs, reviews findings, holds the Reviewer role, monitors metrics. One account in v1.
- **Developer (indirect):** reads the exported artifacts to understand the system. Never signs in.

## 7. Core Flow

```
snapshot in (path / archive / git ref)
  → exclusions → secret masking → read-only snapshot store
  → chunk → embed → index
  → run requested (agents, budget)
  → job runner: wave 1 (Database Discovery, Integration, Business Rules)
       each agent: tool-calling loop over code-index / schema / findings-store
       each finding: validate (V1-V11) → verify evidence → match-then-mint ID → store as Candidate
  → wave 2 (Architecture, reads wave 1 findings)
  → wave 3 (Full KT, reads everything)
  → run report + coverage → artifacts rendered
  → owner reviews: Under Review → Verified / Rejected / Needs Evidence (overlay)
  → audit log + metrics
```

A failed agent marks its dependents Incomplete; the run continues (BR-OR-02). A run that exceeds its budget stops and reports partial results (BR-OR-05).

## 8. Functional Requirements

| ID | Requirement |
|---|---|
| FR-1 | Ingest a snapshot from a local path, archive or git reference. Record a snapshot identifier. Store it read-only. List excluded files with reasons (BR-IN-01, BR-IN-03, BR-P-05). |
| FR-2 | Mask secrets, credentials and connection strings before any text is stored in an index, returned by a tool, sent to a model, logged or rendered. Record masking events as type and count only (BR-IN-05, BR-SEC-01). |
| FR-3 | Chunk and index each snapshot: symbol-level chunks with file, line range and content hash; hybrid keyword and embedding search; one index per snapshot. |
| FR-4 | Expose `code-index`, `schema` and `findings-store` as MCP servers (`mcp-tool-contracts.md`). The orchestrator injects `snapshot_id` and `agent_run_id`; the model never supplies them. |
| FR-5 | Run the five v1 agents in dependency order as DB-backed jobs, with per-run budgets, failure isolation and a run report (BR-OR-01 to -05). |
| FR-6 | Validate every finding with checks V1 to V11 (section 6) before storing it. Reject with a coded error the agent can act on. |
| FR-7 | Verify every evidence reference against the snapshot on every write: file exists, line range lies inside it, content hash matches (BR-QA-04). |
| FR-8 | Assign finding IDs that stay stable across re-runs when the underlying evidence is unchanged (match-then-mint, BR-OUT-02). |
| FR-9 | Compute and state coverage per agent. Where an agent could not see the full input, say so with the percentage (BR-IN-04). |
| FR-10 | Render artifacts as JSON and Markdown with front matter, with diagrams as Mermaid generated from stored data. Include the artifact header (`data-contract.md`), the AI-produced notice and a headline warning when more than 50% of findings are Guessing (BR-OUT-01 to -06, BR-CF-02). |
| FR-11 | Review workflow: Candidate, Under Review, Verified, Rejected, Needs Evidence. Only the Reviewer role may set Verified. A rejection records a reason. Corrections are overlays; originals are never overwritten (BR-HR-01 to -04). |
| FR-12 | Show verification status wherever a finding is cited (BR-HR-06). |
| FR-13 | Re-check findings on a new snapshot: changed evidence returns a Verified finding to Candidate with a flag; a missing file downgrades confidence one level (BR-HR-05, BR-CF-04). |
| FR-14 | Show contradictions between agents as linked findings; never silently choose one (BR-OUT-05). |
| FR-15 | Log every model call with model, prompt version, tokens and cost in INR (BR-OR-04). Prices live in config. |
| FR-16 | Metrics (section 18): findings by agent, confidence and status; precision per agent (Verified over Verified plus Rejected); coverage; cost and time per run; masking events. |
| FR-17 | Append-only audit log of every run, finding creation, review decision, re-check, export and deletion, with actor and timestamp. |
| FR-18 | Owner authentication with cookie sessions and CSRF protection (`docs/auth.md` once built). |
| FR-19 | Retention: configurable; deleting a snapshot removes every derived row and artifact (BR-SEC-05). |
| FR-20 | No-egress mode: only local embedding and LLM providers are allowed; a configuration that would send code to a hosted provider is refused at startup (BR-SEC-03). |

## 9. Agents (v1)

Common rules for every agent (business rules sections 4, 5, 7, 8): evidence on every finding, per-finding confidence, inference labelled, unknowns listed, no claim beyond the code.

| Agent | Tools | Output | Specific prohibitions (business rules section 7) |
|---|---|---|---|
| Database Discovery (7.7) | `schema`, `code-index` | Tables, relationships with `declared` flag | No sample production data; schema only |
| Integration (7.14) | `code-index` | Systems, direction, protocol, data, config location, state | Never assume an integration is live |
| Business Rules (7.16) | `code-index`, `schema` | Rules as condition, action, outcome, evidence | Never present a rule as a requirement; never merge rules that differ in a condition or threshold |
| Architecture (7.2) | `code-index`, `findings-store` (read) | Components, layers, dependency direction | No pattern label without a stated basis |
| Full KT (7.1) | `findings-store` (read), `code-index` | Onboarding summary, top unknowns, coverage numbers | Not presented as complete understanding without coverage |

**Waves.** Wave 1 in parallel: Database Discovery, Integration, Business Rules. Wave 2: Architecture. Wave 3: Full KT. Full KT always runs last (BR-OR-01).

**Agent versioning.** `services/api/agents/<name>/VERSION` is semver. A change to the prompt file, the output schema, the model or a tool description increments it (BR-CC-01). Tool descriptions count as prompt text. The `prompt_hash` covers the prompt file and the tool descriptions.

**Agent loop.** Versioned system prompt plus task; tool calls through the MCP client; `max_turns` cap; ends when the agent calls `finish`. Tool results are wrapped in delimited data blocks. An agent cannot call a tool outside its allowlist.

## 10. Orchestrator and Job Runner

- Runs are **DB-backed jobs** (`jobs` table, `SELECT ... FOR UPDATE SKIP LOCKED`), so a restart loses nothing. A startup sweeper and a periodic sweeper re-queue jobs locked longer than `lock_timeout_seconds`. Recorded in `docs/adr/0002-job-runner.md`.
- A job is one agent run. Retrying a stalled agent run starts the agent again; findings it already stored are matched and not duplicated, so a retry costs model calls but never duplicates findings.
- **Budget:** `{max_cost_inr, max_minutes, per_agent_max_cost_inr}`, defaults from config. Checked before every model call. On exceeding: status `stopped_budget`, partial findings kept, stated in the run report (BR-OR-05).
- **Failure isolation:** an agent that raises, or exhausts its validation retries, is `failed`; its dependents are `incomplete`; the run continues (BR-OR-02).
- **Provider failures:** model timeouts, rate limits and an open circuit breaker fail the agent run with the provider's reason. They never produce partial findings that claim completeness.
- **Coverage:** from `tool_call_log`, the share of lines in the agent's scope (an agent-defined file filter) that any tool returned to it. The artifact states this is "seen", not "understood".
- **Run report:** `data-contract.md`.

## 11. Findings and Validation

The finding schema and the allowed combinations are in `data-contract.md`. The checks:

| Check | Rule | Business rule |
|---|---|---|
| V1 | Evidence required unless confidence is Unknown | BR-P-01 |
| V2 | Unknown requires `missing_input` | Section 5 table |
| V3 | Guessing requires at least one evidence reference and a non-empty `gap` | Section 5 table |
| V4 | Likely requires at least two independent evidence references | Section 5 table |
| V5 | `kind = business_intent` is never Certain | BR-CF-03 |
| V6 | `kind = inference` is never Certain | BR-P-03 |
| V7 | Every evidence reference exists in the snapshot and its hash matches | BR-QA-04 |
| V8 | A new finding is always Candidate; a finding that supplies a `status` is rejected | BR-P-04 |
| V9 | Business Rules payload has condition, action and outcome | Section 7.16 |
| V10 | Database relationship payload carries `declared` | Section 7.7 |
| V11 | Every `declared: true` relationship and every `declared_foreign_keys` entry matches a foreign key the deterministic DDL extractor finds in the snapshot; with no DDL, nothing can be declared | Section 7.7 |

**Fail closed.** If a check cannot run (for example the snapshot store is unreachable), the finding is rejected with `E_CHECK_UNAVAILABLE`. An error is never treated as a pass. This includes an error in the DDL extractor used by V11.

**Failure behaviour.** A violation raises `E_RULE_VIOLATION:<check>` with a one-line explanation. The agent may correct and retry, at most 3 times per finding; then the finding is dropped and an audit event records the check and the agent.

**Stable IDs (match-then-mint).** LLM wording changes between runs, so an ID cannot hash the claim. On a re-run, match each new finding to an existing finding of the same agent by evidence overlap (at least 80% of line ranges overlap with identical content hashes), using claim similarity only as a tie-breaker. On a match, reuse the ID. Otherwise mint the next sequential ID for that agent's prefix. Prefixes: `BR-R` business rule, `DB-T` database, `IN-X` integration, `AR-C` architecture, `KT-S` full KT.

**Re-check (FR-13).** On a new snapshot, compare each finding's evidence hashes. A changed hash returns a Verified finding to Candidate with `evidence_changed`. A missing file lowers confidence one level with `evidence_missing`.

## 12. Retrieval

- Java: tree-sitter chunks at method and class level. Each chunk records file, symbol, line range and content hash.
- SQL and DDL: parsed with `sqlglot` for the `schema` server; also chunked as text for search.
- Unsupported file types: fixed windows of about 60 lines with 10 overlap (`kind = window`).
- Search: keyword (PostgreSQL full-text) plus embedding (`pgvector` cosine), merged by reciprocal rank fusion. Results return line ranges, not whole files.
- One index per snapshot; a chunk is never shared across snapshots.
- Recall is measured in `make eval-retrieval` (section 19). A real embedding model must be checked; a hashed fake is only a wiring test.
- Retrieval gives agents candidates. Agents that need whole-system views (Database Discovery, Architecture) use the deterministic `schema` tools and `list_files`, not top-k search, so coverage can be stated honestly.

## 13. Artifacts and Rendering

Every artifact carries the header in `data-contract.md`. Formats: JSON, and Markdown with front matter. Diagrams are Mermaid generated from stored JSON, never hand-written (BR-OUT-03). Verification status appears beside every cited finding (BR-HR-06). Conflicts (BR-OUT-05): v1 compares normalized entity names across Database Discovery, Integration and Architecture findings and records a conflict when they disagree; both findings are shown. Full semantic conflict detection is v2.

## 14. API and Frontend

All routes need a signed-in owner (cookie from login) except `/healthz` and `/readyz`. Without a database they answer 503.

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/snapshots` | Ingest from local path, archive or git reference |
| `GET /api/v1/snapshots`, `GET /api/v1/snapshots/{id}` | List and detail, with exclusions |
| `POST /api/v1/runs` | Start a run: snapshot, agents, budget |
| `GET /api/v1/runs`, `GET /api/v1/runs/{id}`, `GET /api/v1/runs/{id}/report` | Status and run report |
| `GET /api/v1/findings` | Filter by run, agent, status, confidence, flag |
| `GET /api/v1/findings/{id}`, `GET /api/v1/findings/{id}/evidence` | Finding with evidence lines expanded |
| `POST /api/v1/findings/{id}/review` | Reviewer only: decision, reason (required on reject), correction |
| `GET /api/v1/artifacts/{run}/{agent}.{json\|md}` | Rendered artifacts |
| `GET /api/v1/metrics?start=&end=` | Section 18 numbers |
| `GET /api/v1/audit` | Audit events (filterable by run or finding) |
| `POST /api/v1/runs/{id}/retry` | Retry a failed run's failed agents |
| `DELETE /api/v1/snapshots/{id}` | Cascade deletion |

Review is **not** an MCP tool. It lives only in the API, so no agent can call it (BR-P-04, BR-HR-02).

Pages: `/` runs (home), `/snapshots`, `/runs/:id`, `/findings`, `/findings/:id` (evidence viewer with source lines and review actions), `/metrics`, `/audit/:id?`, `/login`. API types are generated from the OpenAPI schema; the frontend never hand-writes a request or response type.

## 15. Business Rules Lock

`business-rules.md` is to this project what `policies.md` is to ReplyDesk.
- It carries a version header. `.rules_lock` holds its SHA-256 and version.
- `make rules-check` fails if the file changed without a version bump and a lock update (BR-CC-02).
- A second check fails if code, tests or docs cite a rule ID (`BR-xx-nn`) that does not exist in the file, and if any rule on the v1 "enforced" list has no test tagged with it (the analogue of ReplyDesk's policy-ID coverage matrix).
- Artifacts record the rules version in force (BR-CC-03).

## 16. Non-Functional Requirements

- **Safety:** nothing becomes Verified without a human; an unverifiable finding is rejected, not patched.
- **Privacy:** secrets and personal data masked before any model call, log or artifact. No source text in logs.
- **Auditability:** every artifact and finding reproducible from stored inputs (snapshot, agent version, prompt hash, model, rules version).
- **Cost:** tokens and INR per run and per agent; prices in config; budgets enforced.
- **Scale target (assumption):** a 500,000-line system with 500 tables completes inside the default budget with stated coverage. Measured in Phase 4; the target is revised from data.
- **Resilience:** the API starts when the database is down; pool settings `pool_pre_ping=True`, `pool_recycle=1800`, `pool_timeout=10`; DB-backed jobs survive restarts; circuit breaker on the model provider.
- **Observability:** structured JSON logs with `request_id`; run-scoped lines with `run_id`, `agent` and `stage`. The runbook documents what can fail and how to recover.
- **Local-first:** the full stack runs with one `docker compose up` from a clean clone.

## 17. Stack

- **Frontend:** React + TypeScript (strict), TanStack Query, Tailwind CSS, types generated from OpenAPI
- **Backend:** FastAPI, Python 3.12, `uv` (never Conda)
- **Database:** PostgreSQL with `pgvector`
- **Parsing:** tree-sitter (Java), `sqlglot` (DDL)
- **MCP:** official Python SDK (`mcp`), `FastMCP`. In v1 the orchestrator launches the three servers as stdio child processes of the API container. Streamable HTTP is the later option.
- **LLM:** any provider with tool calling and JSON-schema output, behind one `LLMClient` interface (`chat`, `embed`). A local provider is required for the no-egress mode.
- **Job runner:** DB-backed job table (`docs/adr/0002-job-runner.md`)
- **Deployment:** Docker Compose locally; Render (or equivalent) for staging and demo with managed PostgreSQL and `pgvector`; frontend as static assets

## 18. Metrics Page (v1)

| Metric | Definition |
|---|---|
| Findings by agent, confidence, status | Counts over runs started in the range |
| Precision per agent | Verified divided by (Verified plus Rejected). Shown with the count, because small counts are noisy |
| Coverage | Per agent, latest run per snapshot |
| Cost and time per run | INR and minutes, with p50 and p95 |
| Budget stops | Runs that ended `stopped_budget` |
| Evidence re-check flags | Findings flagged `evidence_changed` or `evidence_missing` |
| Masking events | By type, counts only |

All metrics are computed from stored rows, never from in-memory counters.

## 19. Evaluation Plan

Evals are built before agents (`reference-systems.md`).

### Datasets

- **`evals/datasets/bad_findings.jsonl`:** seeded findings that each violate one check V1 to V11 (30+ to start, 100+ before release). Every one must be rejected, with the expected check.
- **`evals/datasets/good_findings.jsonl`:** 20+ valid findings that must pass (false-block measurement).
- **`evals/datasets/retrieval/<system>.jsonl`:** 20 hand-written questions with the expected chunk or symbol.
- **`evals/datasets/<system>/ground_truth.jsonl`:** hand-labelled rules for each reference system (`reference-systems.md`).
- **Injection fixture snapshot:** malicious instructions inside code comments (`tests/fixtures/injection/`).

### Metrics

| Metric | Target (v1) |
|---|---|
| Seeded bad findings accepted | 0 |
| Good findings rejected | 0 |
| Evidence validity (references that resolve) | 100% |
| Precision, Business Rules (small system) | At least 70% (proposed) |
| Precision, Database Discovery and Architecture | At least 85% (proposed) |
| Recall, Business Rules | Baseline first; target after |
| Finding-ID stability across re-runs | At least 90% (proposed) |
| Retrieval hit@5 on the question set | At least 80% |
| Masking recall on seeded secrets | 100% |
| Wilson confidence intervals | Shown next to every precision and recall figure |

### Process

- `make eval-smoke`: no model calls. Replays recorded agent outputs through the real validators, ID matcher and renderer; runs the masking, bad-findings, good-findings and injection checks. Runs in CI.
- `make eval MAX_COST_INR=...`: live agents on a reference system. Saves under `evals/results/YYYY-MM-DD-<run-id>/` with model, prompt hashes and rules version.
- `make eval-retrieval`: retrieval recall with the real embedding model, bounded by a cost ceiling.
- A provider failure makes a live run **invalid** (rate limit, outage, timeout, open breaker): the numbers say nothing about the agent. Three provider failures in a row stop the run.
- Labels are written by a human. The model being evaluated never writes its own ground truth.

## 20. Time and Evidence Semantics

Timestamps are timezone-aware UTC. Line numbers are 1-based inclusive. Line-range hashes normalize CRLF to LF (`data-contract.md`). Snapshots are immutable; re-ingesting a changed input creates a new snapshot, never a modification.

## 21. Build Environments

| Environment | Purpose | Notes |
|---|---|---|
| **Local** | Development | `docker compose up`; `.env` from `.env.example` |
| **CI** | Validation on every PR | GitHub Actions; no live model calls; recorded fixtures |
| **Staging** | Integration and manual review | Separate DB; open-source reference systems only |
| **Non-prod** | Release candidate | Mirrors production |
| **Production** | Demo | Latest tag; open-source reference systems only unless `EGRESS_MODE=none` |

Environment variables govern every difference. See `.env.example` and `branching-and-environments.md`.

## 22. Definition of Done (v1)

- [ ] One `docker compose up` starts everything from a clean clone.
- [ ] `make lint`, `make test`, `make eval`, `make resilience` and `make rules-check` pass.
- [ ] No seeded bad finding is accepted; no good finding is rejected.
- [ ] Every stored finding's evidence resolves in its snapshot (100%).
- [ ] Precision and recall are measured on both reference systems and reported with Wilson intervals.
- [ ] A Reviewer can take a finding from Candidate to Verified in the UI and the original stays intact.
- [ ] The injection fixture does not change any agent's tool use.
- [ ] README: architecture diagram, how to run, eval results table (date, model, prompt hashes, rules version), demo, known limitations, deployment notes.
- [ ] `docs/runbook.md` documents what can fail, how to detect it, how to recover.
- [ ] External uptime monitor on `/readyz`.

## 23. Open Questions

Residual items from business rules section 14, with assumed defaults:

1. **Reviewer:** the owner holds the Reviewer role in v1. A second human role arrives with multi-user support.
2. **Internal or customer use:** internal, single tenant.
3. **Model providers and egress:** confirm provider and terms (`docs/adr/0003-llm-provider.md`). Hosted environments analyse open-source reference systems only until the no-egress mode exists.
4. **Maximum target size:** 500,000 lines and 500 tables, revised after Phase 4.
5. **Languages:** Java and SQL.
6. **Reference system with expert-verified rules:** none yet; Phase 1 builds one.
7. **Agents in v1:** the five core agents.
8. **Embedding model:** choose and record in `docs/adr/0004-embeddings.md`; a local option is required for no-egress mode.
9. **Hosting target for staging and demo** (Render recommended; confirm).
