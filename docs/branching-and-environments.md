# Reverse Engineering App: Branching and Environments

**Version:** 1.0 (2026-12-07)
**Status:** Active. Defines the Git workflow, the branch plan, environments, configuration and promotion path.

---

## 1. Branch Model

| Branch | Purpose | Deploys to |
|---|---|---|
| `main` | Production-ready. Only receives release merges. Protected | Production (on `v*` tag) |
| `develop` | Integration branch. All feature branches merge here. Protected | Staging (automatic) |
| `release/<version>` | Optional stabilisation before a tag | Non-prod |
| `feature/p<phase>-<slug>` | One branch per build-plan deliverable group | CI only |
| `hotfix/<slug>` | Urgent fix from `main`; merged to `main` and `develop` | Production after tag |

Rules:
- Branch from `develop`; merge by pull request with CI green. Squash merge. Delete the branch after merge.
- Commits follow Conventional Commits and cite rule IDs where relevant (`feat(findings): reject Certain business intent [BR-CF-03]`).
- A branch merges only when its validation command (below) passes and `make rules-check` is green.
- Changing `business-rules.md` is its own branch (`feature/rules-<slug>`): version bump, `.rules_lock` update, and a list of affected code and tests.
- Never force-push `develop` or `main`.

---

## 2. Branch Plan

### `feature/p1-foundation`
- **Contains:** 1.1 repo, 1.2 data contract and rules lock, 1.3 DB schema, 1.4 masker, 1.5 snapshot ingest, 1.6 LLM client and fake
- **Merges into:** `develop`
- **Depends on:** nothing
- **Validation:** `make lint && make test && make rules-check`

### `feature/p1-reference-systems`
- **Contains:** 1.7 reference systems and ground truth, 1.8 eval harness skeleton and seeded corpora
- **Merges into:** `develop`
- **Depends on:** `feature/p1-foundation`
- **Validation:** `make test && make eval-smoke`

### `feature/p2-index-and-mcp`
- **Contains:** 2.1 chunking, 2.2 embeddings and index, 2.3 hybrid search, 2.4 code-index server, 2.5 schema server, 2.6 retrieval eval
- **Merges into:** `develop`
- **Depends on:** `feature/p1-foundation`, `feature/p1-reference-systems`
- **Validation:** `make test && make eval-smoke && make eval-retrieval`

### `feature/p3-findings-core`
- **Contains:** 3.1 validators, 3.2 evidence and IDs, 3.3 findings-store server, 3.4 review service
- **Merges into:** `develop`
- **Depends on:** `feature/p1-foundation`
- **Validation:** `make test && make eval-smoke` (95% branch coverage on `findings/`)

### `feature/p3-first-agent`
- **Contains:** 3.5 agent runtime, 3.6 Business Rules agent, 3.7 agent eval, 3.8 baseline
- **Merges into:** `develop`
- **Depends on:** `feature/p2-index-and-mcp`, `feature/p3-findings-core`
- **Validation:** `make test && make eval MAX_COST_INR=100`

### `feature/p4-jobs-orchestrator`
- **Contains:** 4.1 job runner, 4.4 orchestrator, 4.5 run report
- **Merges into:** `develop`
- **Depends on:** `feature/p3-first-agent`
- **Validation:** `make test && make eval-smoke`

### `feature/p4-agents`
- **Contains:** 4.2 Database Discovery, 4.3 Integration, 4.6 Architecture, 4.7 Full KT, 4.8 large-system run
- **Merges into:** `develop`
- **Depends on:** `feature/p4-jobs-orchestrator`
- **Validation:** `make test && make eval-smoke`; live run on both systems

### `feature/p5-api-auth`
- **Contains:** 5.1 health, 5.2 owner auth, 5.3 API, 5.4 artifact renderer, 5.5 API types
- **Merges into:** `develop`
- **Depends on:** `feature/p4-jobs-orchestrator`
- **Validation:** `make test && make check-types`

### `feature/p5-ui`
- **Contains:** 5.6 runs UI, 5.7 findings review UI, 5.8 metrics and audit, 5.9 headers and accessibility
- **Merges into:** `develop`
- **Depends on:** `feature/p5-api-auth`, `feature/p4-agents`
- **Validation:** `make test && make check-types`; manual review of one run

### `feature/p6-hardening`
- **Contains:** 6.1 full eval, 6.2 resilience, 6.3 re-check, 6.4 retention, 6.5 no-egress, 6.6 regression gate, 6.7 injection fixtures
- **Merges into:** `develop`
- **Depends on:** `feature/p5-ui`
- **Validation:** `make test && make eval && make resilience && make rules-check`

### `feature/p6-release`
- **Contains:** 6.8 CI/CD finalisation, 6.9 documentation
- **Merges into:** `develop`, then `release/1.0.0`, then `main`
- **Depends on:** `feature/p6-hardening`
- **Validation:** staging synthetic check green; uptime monitor active

### Dependency graph

```
p1-foundation ─┬─> p1-reference-systems ─┐
               ├─> p2-index-and-mcp <────┤
               └─> p3-findings-core ─────┴─> p3-first-agent
                                                  │
                                       p4-jobs-orchestrator
                                         │            │
                                   p4-agents     p5-api-auth
                                         └──────┬─────┘
                                              p5-ui
                                                │
                                          p6-hardening
                                                │
                                           p6-release
```

`p2-index-and-mcp` and `p3-findings-core` can proceed in parallel once Phase 1 is merged. Ground-truth labelling continues through Phase 3 and must finish before `p3-first-agent` merges.

---

## 3. Environments

| Environment | Branch / trigger | Hosting | Data | Model provider | Purpose |
|---|---|---|---|---|---|
| Local | any | Docker Compose | tiny fixture, small reference system | Fake client; live only for evals | Development |
| CI | every PR | GitHub Actions | fixtures only | Fake client only. Zero live calls | Gates |
| Staging | `develop` merge | Render | open-source reference systems only | Live, low budget | Integration, synthetic check |
| Non-prod | `release/*` or manual | Render | open-source reference systems only | Live | Release rehearsal, full eval |
| Production | `v*` tag, approval | Render | open-source reference systems only unless `EGRESS_MODE=none` | Live or local | The demo |

Staging, non-prod and production analyse **open-source reference systems only** unless `EGRESS_MODE=none` (BR-SEC-03). Never place proprietary code in a hosted environment that calls a hosted provider.

---

## 4. Configuration

All differences between environments are environment variables, read through one typed `Settings` object. `.env.example` lists every variable with a comment; `.env` is gitignored.

| Variable | Notes |
|---|---|
| `ENVIRONMENT` | local, ci, staging, nonprod, production |
| `DATABASE_URL` | PostgreSQL with `pgvector` |
| `SECRET_KEY` | Signs sessions and CSRF tokens. Distinct per environment |
| `OWNER_EMAIL`, `OWNER_PASSWORD_HASH` | Generate the hash with `make owner-hash` |
| `TRUSTED_PROXY_HOPS` | Number of trusted proxies for client IP |
| `CORS_ALLOWED_ORIGINS`, `BASE_URL` | Exact origins; URLs never built from request headers |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` | Provider adapter and model |
| `*_PRICE_INR_PER_1M` | Input and output prices per model; zero prices block live evals |
| `EMBED_PROVIDER`, `EMBED_MODEL` | Embedding provider and model |
| `EGRESS_MODE` | `hosted` or `none` |
| `SNAPSHOT_STORE_PATH` | Read-only snapshot volume |
| `MAX_COST_INR_DEFAULT` | Default per-run budget |
| `LOCK_TIMEOUT_SECONDS`, `SWEEP_INTERVAL_SECONDS` | Job runner |
| `RETENTION_DAYS` | Snapshot retention |

Secrets live in the hosting provider's secret store or GitHub Actions secrets, never in the repository or an image.

---

## 5. Promotion Path

1. `feature/*` PR into `develop`; CI green; squash merge.
2. `staging.yml` deploys `develop`; run the synthetic check (ingest the tiny fixture, start a run, expect a terminal state).
3. Cut `release/<version>` when a phase is complete; `nonprod.yml` deploys it; run `make eval` against a reference system and commit the report.
4. Merge `release/<version>` into `main`; tag `v<version>`; `release.yml` requires CI green on the tagged commit, builds production images, deploys after approval and runs the synthetic check.
5. Merge `main` back into `develop`.

Rollback: redeploy the previous tag. Migrations are backward compatible for one release so a rollback does not need a downgrade.
