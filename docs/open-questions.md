# Open Questions

Append ambiguities here instead of guessing (AGENTS.md section 0). Resolve by editing the owning document.

## OQ-1. Which rules are on the v1 "enforced" list?

- **Raised:** Phase 1.2, 2026-12-09. **Cites:** `spec.md` section 15, `build-plan.md` 1.2.
- `spec.md` says `make rules-check` fails if an enforced rule has no tagged test, but no document lists the enforced rules.
- **Interim:** `.rules_enforced` holds only the rules the 1.2 models enforce (BR-P-01, BR-P-02, BR-CF-03, BR-HR-03). Extend it as each rule gets enforcement code. The owner decides the full list.

## OQ-2. Finding ID prefix `BR-R` looks like a rule ID

- **Raised:** Phase 1.2. **Cites:** `spec.md` section 11 (prefixes), `business-rules.md`.
- Finding IDs such as `BR-R-0001` share the `BR-` stem with rule IDs such as `BR-CF-03`. `check_rule_ids.py` tells them apart by digit count (rule IDs have exactly two digits, finding IDs four or more). That works but is easy to misread in prose.
- Options: keep as is, or rename the business-rules finding prefix. A rename touches `spec.md` and `data-contract.md`.

## OQ-3. `ENVIRONMENT` values vs the single `staging` environment

- **Raised:** Phase 1.1. **Cites:** `branching-and-environments.md` sections 3, 5, 6; `AGENTS.md` section 12.
- The docs still describe nonprod and production. The project decided on one hosted environment, `staging`. `Settings.environment` still accepts all five values until the docs are edited.

## OQ-4. Embedding vector dimension

- **Raised:** Phase 1.3. **Cites:** `build-plan.md` 1.3, ADR 0004 (not yet written).
- `chunk.embedding` is `vector(768)`. pgvector's HNSW and IVFFlat indexes accept at most 2000 dimensions, so the model's full default output may not be indexable. The column size must match whatever ADR 0004 chooses, including the local embedding model needed for `EGRESS_MODE=none` (spec FR-20). Changing it later is a new migration and a re-embed.
- **Interim:** 768, defined once as `EMBEDDING_DIM` in `services/api/db/schema.py`.

## OQ-5. Several 1.3 tables have no field list in any document

- **Raised:** Phase 1.3. **Cites:** `build-plan.md` 1.3 ("every entity in `spec.md` section 4"), `data-contract.md`.
- `spec.md` section 4 is a design decision, not a data model. `data-contract.md` defines Snapshot, File, Chunk, Finding, Evidence, Review and AgentRun. For `run`, `model_call`, `tool_call_log`, `masking_event`, `conflict`, `audit_log` and `jobs` the columns are inferred from BR-OR-04, BR-OUT-05, BR-SEC-01, BR-SEC-05, AGENTS.md sections 4.4, 5 and 8, and `spec.md` sections 10 and 11. Review them before the API code depends on them.

## OQ-6. Is a finding ID unique per project, or per snapshot? (decided 2026-12-09)

- **Raised:** Phase 1.3. **Cites:** `spec.md` section 11 (match-then-mint), `data-contract.md` Finding and Review.
- **Decision (Aditya):** IDs are unique per snapshot. The key is `(id, snapshot_id)` (migration 0002); `evidence`, `review` and `conflict` reference a finding by both columns.
- **Follow-up for `data-contract.md`:** `Review.finding_id` and any "finding ID" reference (for example `full_kt` `references`) now name a finding only together with its snapshot. The contract does not say so yet. The `Review` model keeps its documented fields; the store layer supplies `snapshot_id`. Edit the contract when the review API is built (Phase 4).

## OQ-7. Source encoding and the content hash

- **Raised:** Phase 1.5. **Cites:** `data-contract.md` Conventions ("UTF-8 text of the line range").
- Legacy Java and SQL are often Latin-1 or cp1252. `decode_source` tries UTF-8 (BOM allowed) and falls back to Latin-1, so the same bytes always give the same text and hash. The original encoding is not stored in `File`, and cp1252 text decoded as Latin-1 can differ in a few characters (for example curly quotes). Options: add an `encoding` field to `File`, or keep this and accept the limit.

## OQ-8. What `file_count` counts

- **Raised:** Phase 1.5. **Cites:** `data-contract.md` Snapshot.
- `line_count` says "non-excluded files only"; `file_count` says nothing. It counts every regular file in the input, including excluded ones, so excluded files stay visible. Say so in the contract or change it.

## OQ-9. No local chat model for the no-egress mode (RESOLVED 2026-12-11)

- **Raised:** Phase 1.6. **Cites:** `spec.md` section 17 and FR-20, BR-SEC-03, ADR 0003.
- `EGRESS_MODE=none` now refuses the only implemented provider (Gemini), so agents cannot run in that mode. A local chat adapter (for example an OpenAI-compatible local server) is needed before the no-egress deployment is real. ADR 0004 covers local embeddings only.
- Decide whether v1 ships a local chat adapter or documents no-egress as embeddings-and-retrieval only.
- **Resolved 2026-12-11 (owner confirmed):** v1 ships the `openai_compat` adapter (ADR 0003). Whether a given local model is good enough for agents is a separate, measured question (smoke script, then evals).

## OQ-10. V8 is not a rejection, but the bad-findings corpus expects rejections

- **Raised:** Phase 1.8. **Cites:** `spec.md` sections 11 and 19, `data-contract.md` Allowed combinations, BR-P-04.
- V8 says the caller's `status` is ignored and a new finding is always Candidate. A finding that sends `status: Verified` is therefore not rejected, so it cannot be a row in a corpus whose rule is "every row must be rejected". `create_finding` also takes no `status` at all (`mcp-tool-contracts.md` section 4).
- `bad_findings.jsonl` has no V8 rows. V8 should get a unit test in 3.1 (submitted status ignored, stored status Candidate), not a corpus row. Confirm, or say that a supplied `status` must be rejected instead (a stricter reading that changes V8).

## OQ-11. "Inferred from naming, marked declared" is not caught by V10

- **Raised:** Phase 1.8. **Cites:** `spec.md` section 11 V10, AGENTS.md section 10 (adversarial tests), BR section 7.7.
- V10 only requires that a relationship payload carries `declared`. A relationship inferred from column names but sent with `declared: true` passes V10, and V7 passes too if the cited lines are real. AGENTS.md lists this case as a mandatory adversarial test.
- A check could compare `declared: true` with the table's declared foreign keys in the schema server (Phase 2). Until someone decides, this case is caught only by the human Reviewer. Decide whether it becomes a new check (V11) in 3.1.
