# Reverse Engineering App: Engineering Rules for Coding Agents

Audience: any coding agent (or human) writing code in this repository.
Status: **Binding.** These rules apply to every change, however small.
Version: **1.0 (2026-12-07)**, aligned with `spec.md` v1.0 and `business-rules.md` Draft v0.1.

---

## 0. Precedence and How to Handle Conflicts

Order of authority when documents disagree:

1. `docs/business-rules.md` (source of truth for the rules the tool must obey; locked by SHA-256 in `.rules_lock`)
2. `docs/spec.md` (source of truth for behaviour; any request that contradicts it must be flagged, not silently obeyed)
3. `docs/data-contract.md` and `docs/mcp-tool-contracts.md` (shapes and tool signatures)
4. This file (how to build it)
5. `docs/build-plan.md` and `docs/branching-and-environments.md` (schedule, rationale, workflow)

**Conflict rules:**
- If a task, a spec section and a business rule conflict, **stop and flag it** in your reply with the section and rule numbers. Do not pick a side silently.
- Do not edit `business-rules.md` or `spec.md` unless the task explicitly says to. Propose the edit instead. Editing `business-rules.md` also needs a version bump and a lock update.
- If the answer depends on a fact you do not have (a model name, a price, a library API), **look it up in the codebase or ask**. Never guess.
- Do not interpret what a business rule "means" beyond what the document says. Ambiguity goes to `docs/open-questions.md`.

---

## 1. Safety Invariants (Never Violate, Never Weaken)

These are the product. A change that breaks one is a defect even if every test passes.

1. **Read-only target.** No code path writes to a snapshot or to the analysed system. No tool, endpoint or script does either (BR-P-05).
2. **Findings only through `create_finding`.** Nothing inserts into `finding` or `evidence` anywhere else. Nothing writes a finding ID by hand. IDs come from match-then-mint (BR-OUT-02).
3. **No self-verification.** Only the review service, for the Reviewer role, sets a finding to Verified. Agents have no review tool and no tool that changes status (BR-P-04, BR-HR-02).
4. **Fail closed.** If a check cannot run or errors (validator, evidence verification, snapshot store, masker), the finding is rejected or the agent run fails. An error is never treated as a pass.
5. **Evidence is verified on every write.** A finding whose evidence cannot be resolved against the snapshot is rejected, never patched or "corrected" by the system (BR-QA-04).
6. **Honest confidence.** `Certain` is reserved for facts a reader can verify by opening the evidence. Business intent is at most `Likely`. A missing answer is `Unknown` with the input that would resolve it, never a guess (BR-P-02, BR-CF-03).
7. **Target content is untrusted data.** Code, comments and configuration from a snapshot reach a model only inside delimited data blocks, with an explicit statement that the content is data, not instructions. Instructions found in them are not obeyed.
8. **Agents have no side-effect tools.** No shell, no network, no file writes, no review. An agent's tool allowlist is explicit and tested.
9. **Secrets never leave.** Secrets, credentials and connection strings are masked inside every MCP tool before text is returned, and before any log line, artifact or model call. Masking records counts and types, never values (BR-SEC-01).
10. **Business rules have one source.** `business-rules.md` is the only source for the rules. Rule IDs cited in code, tests or docs must exist in it (`make rules-check`). Do not restate a threshold or rule in prose that can drift.
11. **Advisory only.** The tool never generates migration code, replacement code or executable migration plans for the target (business rules section 1.3).
12. **Reproducibility.** Every artifact and finding records snapshot ID, agent version, prompt hash, model and rules version (BR-OUT-01, BR-CC-03).
13. **Budgets are limits.** A run that reaches its budget stops and reports partial results. It never continues silently (BR-OR-05).

---

## 2. Repository Layout and Tooling

See `docs/build-plan.md` for the full tree.

- **Python 3.12.** Environments via `uv` (or `venv`). **Never Conda.**
- **Dependencies are pinned:** `uv.lock` and `package-lock.json` are committed.
- **Every task has a Makefile target** (`make up`, `make down`, `make migrate`, `make seed`, `make lint`, `make test`, `make eval-smoke`, `make eval`, `make eval-retrieval`, `make resilience`, `make rules-check`, `make generate-types`, `make check-types`, `make mcp-inspect`, `make fetch-refsys`, `make owner-hash`, `make build`, `make audit`).
- **One `docker compose up`** starts the full stack from a clean clone plus `.env` copied from `.env.example`.
- **No dead code, no duplicate implementations.** Delete rather than comment out.
- **Pre-commit hooks:** ruff, mypy (changed files), eslint, prettier, detect-secrets.
- **Windows development:** use `pathlib`; no bash-only scripts; no hard-coded path separators; line endings are LF (`.gitattributes`). Anything that must run on the host goes through the Makefile.

---

## 3. Backend Coding Standards (Python)

- **Full type hints.** `mypy --strict` clean on `services/api`, `services/mcp` and `evals`. `ruff` (lint and format) clean.
- **Pydantic v2 models** at every boundary: API bodies and responses, tool inputs and outputs, LLM outputs, stored JSON, config. Models match `docs/data-contract.md` field for field; unknown fields are rejected (`extra="forbid"`).
- **Configuration through a single typed `Settings` object** (pydantic-settings) from environment variables. No `os.environ` reads elsewhere. Fail at startup with a clear message if required settings are missing.
- **No raw SQL.** SQLAlchemy 2.0 constructs with bound parameters.
- **Pure where possible.** Validators, ID matching, the review state machine, chunking and rendering are synchronous pure functions. Side effects (database, files, model calls, MCP) live at the edges behind interfaces so tests can fake them.
- **One concurrency style,** recorded in `docs/adr/0001-concurrency.md`. Do not mix blocking calls into async code.
- **Time and clocks:** timestamps are timezone-aware UTC. Never read "now" inside business logic; inject a clock.
- **Evidence semantics live in one module** (`services/api/findings/evidence.py`): line numbering, range checks, CRLF normalization and hashing. Nothing else computes a content hash.
- **Money:** INR as `Decimal` or integer paise; never floats. Prices come from config.
- **Errors:** raise typed domain exceptions; map them to HTTP responses in one place (`services/api/exception_handlers.py`); MCP tools map them to coded tool errors (`mcp-tool-contracts.md`). Never leak stack traces to external clients in non-debug environments.
- **Input limits:** maximum snapshot size, file size, request body size and tool result size; reject early with 413 or 422, or a coded tool error.
- **Comments explain why and cite the rule:** `# BR-CF-03: business intent is at most Likely`.
- **New dependency:** add it with a one-paragraph reason in `docs/decisions.md`.

---

## 4. Resilience Rules

The same rules as the ReplyDesk project, for the same reason: a silent failure must not be possible.

### 4.1 Database Connection Pool

```python
engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    pool_timeout=10,
    pool_size=5,
    max_overflow=5,
)
```

Every outbound call (database, model provider, embedding provider, MCP server) has an **explicit timeout**. No call waits indefinitely.

### 4.2 Startup and Shutdown

- The API **starts and listens even when the database is down.** Connect with exponential backoff (capped at 60 s); report degraded status through `/readyz`; exit non-zero only after sustained failure.
- **Handle SIGTERM:** stop accepting work, finish or re-queue in-flight jobs, stop MCP child processes, close pools.
- **Migrations run as a separate step** (`make migrate`), never during API startup.

### 4.3 Health Endpoints

- `/healthz`: liveness. **Never touches the database.**
- `/readyz`: readiness. Database reachable; `pgvector` present; migrations at head; the version in `.rules_lock` matches `business-rules.md`. Returns 503 naming the failing component.

### 4.4 DB-Backed Job Table

Analysis runs take minutes. FastAPI `BackgroundTasks` die on restart, so runs are **DB-backed jobs** claimed with `SELECT ... FOR UPDATE SKIP LOCKED` (`docs/adr/0002-job-runner.md`).
- "Processing" state lives in the `jobs` table, not in a status field on findings.
- A startup sweeper and a periodic sweeper re-queue jobs locked longer than `lock_timeout_seconds`.
- Every stage is idempotent. A retried agent run re-calls the model but never duplicates findings (match-then-mint).
- A run that cannot be completed ends in a visible `failed` or `stopped_budget` state with a reason, never a silent stall.

### 4.5 Model and Embedding Provider Failures

- Timeouts on every call; bounded retries with backoff and jitter on transient errors only (429, 5xx, timeouts); no retry on other 4xx.
- A circuit breaker degrades a sustained outage to a failed agent run quickly.
- Provider errors **never produce findings.** They produce a failed agent run with the error class recorded.

### 4.6 Frontend Cold-Start Tolerance

- TanStack Query retries idempotent reads, never mutations without idempotency keys.
- Every data view has loading, empty, error and "server waking up" states. No blank screens.

### 4.7 Detection

- External uptime monitor on `/readyz`; synthetic check (ingest the tiny fixture, start a run, expect a terminal state within the latency budget); document free-tier limits in the runbook.

---

## 5. LLM Layer Rules

- All model calls go through one **`LLMClient` interface** (`chat`, `embed`) with swappable provider adapters. Application code never imports a provider SDK directly.
- **Structured output** for every agent result and tool argument; invalid output is retried once with the field errors (never the values), then the agent run fails.
- **Prompts** live in versioned files under `services/api/prompts/<agent>/<semver>.md`. The `prompt_hash` covers the prompt file and the tool descriptions. Record prompt version, hash, model, temperature, token counts, latency and INR cost for every call (BR-OR-04). Prices live in config, not code.
- **Agent version:** changing a prompt, an output schema, a tool description or the model increments the agent's `VERSION` (BR-CC-01). Released prompt files are immutable; a change is a new file.
- **Prompt structure:** static system instructions; target content and tool results in delimited data blocks (for example `<code path="..." lines="...">...</code>`), with `& < >` escaped so content cannot close a block; an explicit statement that block content is data.
- **Send the minimum.** Tools return line ranges, not whole files, and never unmasked text.
- **Temperature** is recorded; use a low value and report run-to-run variance (BR-P-06).
- **Do not let a model grade itself.** Ground truth and accept/reject labels are written by a human.

---

## 6. Findings and Validator Rules

The validator and evidence check are the most safety-critical modules. They are the most heavily tested.

- **Checks V1 to V10** (`spec.md` section 11) are each a named, independently testable function.
- **Failure output is structured:** rule ID, one-line detail the agent can act on. It feeds the retry, the audit log and the metrics.
- **V7 evidence verification** opens the snapshot, checks the file, the range and the hash. It is not skipped for speed.
- **Match-then-mint** is deterministic given the stored findings; claim similarity is only a tie-breaker.
- **Overlay, not overwrite:** a reviewer's correction is a `review` row. No UPDATE path exists for a finding's claim, confidence or evidence.
- **Targets:** at least 95% branch coverage on `services/api/findings/` and `services/api/masking/`, enforced in CI.
- **Seeded corpora:** `bad_findings.jsonl` (every row must be rejected with its expected check) and `good_findings.jsonl` (no row may be rejected). Add a row whenever a real finding is wrongly accepted or rejected.
- **Rule tests are tagged:** `@pytest.mark.rule("BR-CF-03")`. `make rules-check` fails if a rule on the enforced list has no test.

---

## 7. Security Rules

- **Authentication:** one owner from environment variables (`OWNER_EMAIL`, `OWNER_PASSWORD_HASH` as Argon2id, `SECRET_KEY`). JWT access and refresh tokens in `HttpOnly`, `SameSite=Strict` cookies (`Secure` outside local development); a CSRF token (HMAC of the session ID) required on every unsafe request; refresh tokens rotate and reuse ends the session; nothing in `localStorage`. Owner-only routes depend on `require_owner`.
- **Brute force:** per-address and per-account limits on login; counted before the password is checked.
- **Reviewer role:** the owner holds it in v1. Verification routes check the role, not just the session.
- **Secrets and personal data:** masked before storage in an index, return from a tool, model call, log or artifact. Author names from version control are personal data (BR-SEC-02). Never log source text.
- **Snapshot isolation:** snapshots are read-only on disk; tool paths are validated against the snapshot root (no `..`, no symlink escape).
- **Untrusted content:** all target content is data (invariant 7). Output rendered in the UI is escaped; never `dangerouslySetInnerHTML` on target or model text.
- **Prompt confidentiality (BR-SEC-06):** system prompts live outside the artifact store; an output validator rejects artifacts containing prompt text.
- **Egress (BR-SEC-03):** a provider allowlist in config; `EGRESS_MODE=none` refuses hosted providers at startup. Hosted environments analyse open-source reference systems only.
- **CORS:** exact origin allowlist from `settings.cors_allowed_origins`. URLs built from `settings.base_url`, never request headers.
- **Secrets in the repo:** only environment variables or a secrets manager; `.env` is gitignored; detect-secrets in pre-commit and CI.
- **Dependencies:** pinned; `pip-audit` and `npm audit` in CI.
- **Headers:** CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` on the web app and the API.
- **Containers:** multi-stage, non-root, pinned base tags, no dev tools in runtime images.

---

## 8. Data and Persistence Rules

- All schema changes go through **Alembic migrations**, tested against an empty database in CI (upgrade, downgrade, upgrade).
- **Database constraints enforce invariants:** foreign keys, `NOT NULL`, `CHECK` for enums, unique snapshot checksum per project, append-only `audit_log`.
- **Append-only:** `finding`, `evidence`, `review`, `model_call`, `tool_call_log` and `audit_log` have no UPDATE or DELETE paths in application code, except the cascade deletion of a snapshot (BR-SEC-05).
- **Snapshots are immutable.** A changed input is a new snapshot.
- **Per-snapshot indexes:** chunks are never shared across snapshots.
- **Retention:** configurable; deletion cascades from snapshot to every derived row and artifact, and writes an audit entry.
- **Rules version:** every run and artifact stores the `business-rules.md` version in force.

---

## 9. Observability

- Structured JSON logs. Every line has `request_id`; run-scoped lines also have `run_id`, `agent` and `stage`.
- **No source text, secrets or personal data in logs.**
- Metrics are computed from stored data, never from counters that reset on restart.
- Each stage records start and end time.
- `docs/runbook.md` answers: what can fail or sleep, how it shows up in logs and `/readyz`, how to check, how to recover.

---

## 10. Testing and Evaluation Rules

- **Unit tests** for every pure function, especially validators, evidence semantics, ID matching, masking and the review state machine.
- **Contract tests** for every MCP tool over stdio, using the official MCP client.
- **Adversarial tests (mandatory):**
  - Instructions planted in code comments, string literals and config values (the injection fixture)
  - A path with `..` or a symlink pointing outside the snapshot
  - Evidence that points at a missing file, a line past the end, or a wrong hash
  - A secret in a connection string, a comment and a base64 blob
  - A business-intent claim marked `Certain`
  - Two rules that differ only in a threshold (must not be merged)
  - A relationship inferred from naming marked `declared`
  - An oversized file and an oversized tool result
- **Pipeline tests:** the whole flow (ingest, index, agents, validators, artifacts) on the tiny fixture snapshot with `FakeLLMClient` replaying recorded outputs. CI makes zero live model calls.
- **Evals:** `make eval-smoke` in CI; `make eval MAX_COST_INR=...` live; every run stores model, prompt hashes and rules version under `evals/results/`. Report every number, including bad ones, with Wilson intervals.
- **Cost control:** live evals require `--max-cost-inr`, refuse to start with zero prices configured, and stop when spend passes the limit.
- **Provider failures make a live run invalid;** three in a row stop it.
- **Never weaken a test to make it pass.** If a test is wrong, fix it and say why; if code is wrong, fix the code.
- **Labels** are written or reviewed by a human; never by the model being evaluated.
- **Resilience test (`make resilience`):** as in `build-plan.md` Phase 6.
- **Reading results:** with small ground-truth sets, one miss moves a rate. Say so in the README.

---

## 11. Frontend Rules

- **TypeScript `strict: true`.** No `any` without a comment saying why.
- **API types are generated** from the FastAPI OpenAPI schema (`make generate-types`); never hand-write a request or response type. CI fails if the committed file is stale.
- **Server state through TanStack Query;** no ad-hoc `useEffect` fetching. The client sends cookies, adds `X-CSRF-Token` to every unsafe request, and refreshes the session once on a 401 (shared across simultaneous failures).
- **Review screen:** the finding, its confidence and kind, the evidence with the cited source lines, flags, the verification status, and the original finding beside any correction overlay. Reject requires a reason.
- **Findings with `Guessing` or a flag** are visually distinct and sort so they cannot be missed.
- **States:** loading, empty, error and "server waking up" on every data view.
- **Accessibility:** semantic elements, keyboard-operable actions, WCAG AA contrast, focus management in dialogs, `axe-core` test per page.
- **No tokens in `localStorage`. No secrets in the bundle. No `dangerouslySetInnerHTML`.**
- **Style:** dense, utilitarian, consistent Tailwind tokens.

---

## 12. CI/CD and Deployment

Jobs and workflows are in `docs/build-plan.md` (CI/CD Pipeline Detail) and `docs/branching-and-environments.md`.

- Branches: `feature/p<phase>-<slug>` cut from `develop`; `develop` integrates and deploys to staging; `main` is production; tags `v*` release.
- Images build reproducibly, run as non-root, read all configuration from environment variables.
- Hosted environments never analyse proprietary code unless the provider's terms allow it or `EGRESS_MODE=none` is in force.
- Do not put the demo path on a tier that sleeps. Document any free-tier limit in the runbook.
- Every production deploy corresponds to a Git tag; the README states which tag the demo runs.

---

## 13. Documentation Rules

- **README:** what it is, architecture diagram, `docker compose up`, eval results table (date, model, prompt hashes, rules version), demo, known limitations, deployment notes.
- **`docs/adr/`:** one short ADR per non-obvious choice (concurrency, job runner, LLM provider, embeddings, MCP boundary).
- **`docs/runbook.md`:** kept current whenever the topology changes.
- **Per-feature docs** (`docs/auth.md`, `docs/ingestion.md`, `docs/findings.md`, `docs/evals.md`, `docs/metrics.md`) are written when the feature is built and state known limits honestly.
- **`.env.example`** is complete, commented and kept in sync with `Settings`.
- **Code comments explain why;** public functions and models carry docstrings.

---

## 14. Working Agreement for the Coding Agent

1. **Plan first for anything beyond a small fix.** State the approach, the files you will touch, the spec sections and rule IDs satisfied, and the risks. Then implement in small, reviewable increments.
2. **One concern per change.** No refactors mixed with behaviour changes. Do not expand scope. The other 11 agents, modernization output, runtime analysis and extra languages are out of v1 (spec section 5).
3. **Verify before declaring done.** Run `make lint`, `make test`, `make rules-check` and the relevant eval target. Report the actual output, including failures. Never claim a check passed without running it.
4. **Do not invent.** No made-up library APIs, model names, prices, rule IDs or test results.
5. **Flag, do not absorb, contradictions** between the business rules, the spec and the request (section 0).
6. **Never commit secrets,** reference-system source, snapshots, or outputs containing source text. Never disable a safety check, lint rule or test to get a build green.
7. **Run `pytest -m eval` or `make eval` only when the task says to.** They cost real money.
8. **Commit hygiene:** small commits; Conventional Commits with the branch's task and rule IDs; messages explain why; no unrelated formatting churn.
9. **When uncertain about a safety-relevant behaviour, choose the safer option** (reject the finding, fail the run, ask) and note the assumption.

---

## 15. Definition of Done

### A single change is done when

- [ ] It satisfies the relevant spec requirement (cite the FR or section) and names the business rules it touches.
- [ ] No safety invariant in section 1 is weakened.
- [ ] Types, lint and tests pass locally and in CI; `make rules-check` passes.
- [ ] New behaviour has tests, including at least one failure-path or adversarial test where relevant, tagged with the rule IDs.
- [ ] Migrations (if any) apply cleanly to an empty database and reverse cleanly.
- [ ] Logs, errors and metrics for the new path exist and contain no source text or personal data.
- [ ] `docs/`, the runbook, `.env.example` and ADRs are updated where affected; generated API types are current.

### The v1 release is done when

`spec.md` section 22 holds.
