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

## OQ-4. Embedding vector dimension (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner confirmed):** 768, with `embeddinggemma` locally and `gemini-embedding-001` requested at 768 when hosted. See ADR 0004.

- **Raised:** Phase 1.3. **Cites:** `build-plan.md` 1.3, ADR 0004 (not yet written).
- `chunk.embedding` is `vector(768)`. pgvector's HNSW and IVFFlat indexes accept at most 2000 dimensions, so the model's full default output may not be indexable. The column size must match whatever ADR 0004 chooses, including the local embedding model needed for `EGRESS_MODE=none` (spec FR-20). Changing it later is a new migration and a re-embed.
- **Interim:** 768, defined once as `EMBEDDING_DIM` in `services/api/db/schema.py`.

## OQ-5. Several 1.3 tables have no field list in any document (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner decided):** accept the tables as built. Three follow-ups for Phase 4, cheap to change while no data exists: (1) `audit_log` has no `run_id` or `finding_id` column, but `GET /api/v1/audit` filters by both; (2) `run.status` is undefined in any document, and `RUN_STATUS` copies the agent-level set with `pending` renamed to `queued`; (3) `jobs` has no explicit link to `agent_run`, though `spec.md` section 10 says a job is one agent run. Editing the migration in place is safe only while nothing is deployed to staging.

- **Raised:** Phase 1.3. **Cites:** `build-plan.md` 1.3 ("every entity in `spec.md` section 4"), `data-contract.md`.
- `spec.md` section 4 is a design decision, not a data model. `data-contract.md` defines Snapshot, File, Chunk, Finding, Evidence, Review and AgentRun. For `run`, `model_call`, `tool_call_log`, `masking_event`, `conflict`, `audit_log` and `jobs` the columns are inferred from BR-OR-04, BR-OUT-05, BR-SEC-01, BR-SEC-05, AGENTS.md sections 4.4, 5 and 8, and `spec.md` sections 10 and 11. Review them before the API code depends on them.

## OQ-6. Is a finding ID unique per project, or per snapshot? (decided 2026-12-09)

- **Raised:** Phase 1.3. **Cites:** `spec.md` section 11 (match-then-mint), `data-contract.md` Finding and Review.
- **Decision (Aditya):** IDs are unique per snapshot. The key is `(id, snapshot_id)` (migration 0002); `evidence`, `review` and `conflict` reference a finding by both columns.
- **Follow-up for `data-contract.md`:** `Review.finding_id` and any "finding ID" reference (for example `full_kt` `references`) now name a finding only together with its snapshot. The contract does not say so yet. The `Review` model keeps its documented fields; the store layer supplies `snapshot_id`. Edit the contract when the review API is built (Phase 4).

## OQ-7. Source encoding and the content hash (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner decided):** add an `encoding` field to `File` so a later decoder change cannot alter old snapshots, and change the fallback to try UTF-8 (BOM allowed), then cp1252, then Latin-1 for the bytes cp1252 leaves undefined. `snapshot_id` derives from the checksum, which derives from decoded text, so the pin matters. Implemented 2026-12-18 in migration `0003_file_encoding`, `detect_encoding` and `decode_source(data, encoding)`. Snapshots hashed under the old decoder have NULL `encoding` and must be re-ingested (new `snapshot_id`). Every reader of decoded text (`get_file`, chunking) must use the stored encoding.

- **Raised:** Phase 1.5. **Cites:** `data-contract.md` Conventions ("UTF-8 text of the line range").
- Legacy Java and SQL are often Latin-1 or cp1252. `decode_source` tries UTF-8 (BOM allowed) and falls back to Latin-1, so the same bytes always give the same text and hash. The original encoding is not stored in `File`, and cp1252 text decoded as Latin-1 can differ in a few characters (for example curly quotes). Options: add an `encoding` field to `File`, or keep this and accept the limit.

## OQ-8. What `file_count` counts (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner decided):** keep as is. `file_count` counts every regular file including excluded ones; documented in `data-contract.md` Snapshot. VCS directories and links are not counted.

- **Raised:** Phase 1.5. **Cites:** `data-contract.md` Snapshot.
- `line_count` says "non-excluded files only"; `file_count` says nothing. It counts every regular file in the input, including excluded ones, so excluded files stay visible. Say so in the contract or change it.

## OQ-9. No local chat model for the no-egress mode (RESOLVED 2026-12-11)

- **Raised:** Phase 1.6. **Cites:** `spec.md` section 17 and FR-20, BR-SEC-03, ADR 0003.
- `EGRESS_MODE=none` now refuses the only implemented provider (Gemini), so agents cannot run in that mode. A local chat adapter (for example an OpenAI-compatible local server) is needed before the no-egress deployment is real. ADR 0004 covers local embeddings only.
- Decide whether v1 ships a local chat adapter or documents no-egress as embeddings-and-retrieval only.
- **Resolved 2026-12-11 (owner confirmed):** v1 ships the `openai_compat` adapter (ADR 0003). Whether a given local model is good enough for agents is a separate, measured question (smoke script, then evals).

## OQ-10. V8 is not a rejection, but the bad-findings corpus expects rejections (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner decided):** V8 rejects a supplied `status` with `E_RULE_VIOLATION:V8`. `spec.md` V8 and `data-contract.md` updated. Add a `bad_findings.jsonl` row and a 3.1 unit test.

- **Raised:** Phase 1.8. **Cites:** `spec.md` sections 11 and 19, `data-contract.md` Allowed combinations, BR-P-04.
- V8 says the caller's `status` is ignored and a new finding is always Candidate. A finding that sends `status: Verified` is therefore not rejected, so it cannot be a row in a corpus whose rule is "every row must be rejected". `create_finding` also takes no `status` at all (`mcp-tool-contracts.md` section 4).
- `bad_findings.jsonl` has no V8 rows. V8 should get a unit test in 3.1 (submitted status ignored, stored status Candidate), not a corpus row. Confirm, or say that a supplied `status` must be rejected instead (a stricter reading that changes V8).

## OQ-11. "Inferred from naming, marked declared" is not caught by V10 (RESOLVED 2026-12-18)

- **Resolved 2026-12-18 (owner decided):** add V11. It covers both the relationship `declared` flag and `declared_foreign_keys`, and calls the same deterministic DDL extraction function the `schema` server uses (2.5), not the MCP server. A `declared: true` claim with no matching foreign key is rejected as `E_RULE_VIOLATION:V11`, including when the snapshot has no DDL. An extractor error gives `E_CHECK_UNAVAILABLE`. Tests must cover composite keys and `ALTER TABLE ... ADD FOREIGN KEY`. Validators go to 3.1; the extractor arrives with 2.5.

- **Raised:** Phase 1.8. **Cites:** `spec.md` section 11 V10, AGENTS.md section 10 (adversarial tests), BR section 7.7.
- V10 only requires that a relationship payload carries `declared`. A relationship inferred from column names but sent with `declared: true` passes V10, and V7 passes too if the cited lines are real. AGENTS.md lists this case as a mandatory adversarial test.
- A check could compare `declared: true` with the table's declared foreign keys in the schema server (Phase 2). Until someone decides, this case is caught only by the human Reviewer. Decide whether it becomes a new check (V11) in 3.1.

## OQ-12. Validator edge cases 3.1 had to decide (RESOLVED 2026-12-23)

- **Resolved 2026-12-23 (owner decided):** all three confirmed. The `declared_foreign_keys` format is now in `data-contract.md`; `E_INVALID_INPUT`, `E_UNAVAILABLE` and `E_CHECK_UNAVAILABLE` are in `mcp-tool-contracts.md` section 1; unreadable DDL gives `E_CHECK_UNAVAILABLE`. The strict `declared` boolean stands.

- **Raised:** Phase 3.1. **Cites:** `spec.md` section 11, `data-contract.md` Agent payloads, `mcp-tool-contracts.md` section 1.
- **Format of `declared_foreign_keys`.** The contract only gives the example `customer_id -> customer.customer_id`. V11 parses `col[, col] -> table.col[, col]` (composite keys comma-separated, schema-qualified tables keep their dots). An entry in any other shape is rejected as V11. Confirm this format, or give another one.
- **Input errors have no code.** A submission that is not shaped like a finding (unknown or missing field, an agent-supplied `id` or `snapshot_id`, a malformed non-evidence payload) raises `InvalidFindingInput`, code `E_INVALID_INPUT`. The contract lists only `E_NOT_FOUND`, `E_INVALID_RANGE`, `E_LIMIT` and `E_RULE_VIOLATION:<check>`, and `E_UNAVAILABLE` was added in 2.4 the same way. Add both to `mcp-tool-contracts.md` section 1, or map this one to `E_RULE_VIOLATION`.
- **`declared` is strict.** `DbRelationshipPayload.declared` now accepts only a JSON boolean; `1`, `0` and `"true"` fail V10 (fail closed). An agent that sends text booleans will be told to retry.
- **Unreadable DDL.** If the extractor lists an unreadable statement and a declared key is not found elsewhere, V11 raises `E_CHECK_UNAVAILABLE` rather than rejecting, because the statement might hold that key. A snapshot with one unparseable table statement therefore blocks every unmatched `declared` claim until the DDL is readable.
- **A table finding's `name`.** V11 does not require the table to exist when `declared_foreign_keys` is empty, only that each listed key exists. Evidence (V7) is what ties the finding to the file.

## OQ-13. How match-then-mint reads the spec (RESOLVED 2026-12-23)

- **Raised:** Phase 3.2. **Cites:** `spec.md` section 11 (Stable IDs) and section 10, FR-8, BR-OUT-02, BR-QA-05.
- **"80% of line ranges overlap with identical content hashes."** Taken literally, two ranges with identical hashes have identical text, so this is close to "same file, same range". Implemented: a new range matches a stored range when they cite the same file, share at least one line and have the same hash; each stored range matches once; score = matched pairs divided by the larger range count. A re-run that cites slightly different lines (a different hash) mints a new ID. **Decided (owner, 2026-12-23): keep this strict rule until a live run shows real churn.**
- **Two findings on the same lines in one run.** Two rules that differ only in a threshold can cite the same lines, so evidence alone would give them one ID and lose one finding. Implemented: a stored finding already matched or minted in the current run is not matched again (`taken`). Retry of a whole run still matches, because the previous run's findings are not in `taken`.
- **Findings with no evidence (Unknown).** Resolved (owner, 2026-12-23): an Unknown finding reuses the ID of a stored Unknown finding of the same agent with an identical claim (lower-cased, whitespace collapsed). A reworded claim is minted, and a claim in the same run is not matched twice. `missing_input` is not compared.
- **Which stored findings are passed in:** decided in 3.3: this snapshot only, same agent. Keeping an ID on a new snapshot is the re-check (FR-13).

## OQ-14. What BR-HR-01 leaves out of the review state machine (RESOLVED 2026-12-23)

- **Raised:** Phase 3.4. **Cites:** BR-HR-01 to BR-HR-05, FR-11, FR-13, `data-contract.md` Review.
- **Resolved 2026-12-23 (owner decided: "yes add them"):** a decided finding (Verified, Rejected or Needs Evidence) can be reopened to Under Review. That gives Needs Evidence a way out and lets a mistaken decision be undone without editing history. Implemented in `review.TRANSITIONS`. This extends the flow in BR-HR-01; `business-rules.md` is not edited.
- **Decided (owner, 2026-12-23): decide when FR-13 is built.** Re-check (BR-HR-05): "Reverts to Candidate with a flag" needs a way to record that. `review.decision` has no `candidate` value and findings are never edited, so it needs a new decision value (a contract and migration change) or a separate re-check row. Decide before FR-13 is built.
- **One-step verification: decided (owner, 2026-12-23): keep two steps.** A Candidate goes through Under Review; the UI can send both reviews with one click. `business-rules.md` is not changed.
- **Who may do what.** All four decisions need the Reviewer role, not only Verified (BR-HR-02 names Verified). With one owner in v1 this makes no difference.
- **Corrections to `declared` relationships** are re-checked against the DDL only when the caller supplies the snapshot; without it the review fails closed.

## OQ-15. How the agent runtime counts retries and stops (PARTLY RESOLVED 2026-12-23)

- **Cites:** spec sections 9 and 11, AGENTS.md section 5, BR-OR-05.
- **Resolved 2026-12-23 (owner: "at most 3 retries is okay"):** the retry limit stays at 3 and is counted as below. The other points stay open.
- **"At most 3 times per finding" (spec section 11).** The runtime cannot tell that a corrected finding is the same finding as the rejected one, because the correction changes the text. It counts consecutive rejected `create_finding` calls instead: the fourth in a row is dropped (the model is told `E_RETRY_EXHAUSTED`, and an `AgentEvent` carries the check and agent for the audit log), and a stored finding resets the count. Other errors (`E_INVALID_INPUT`, `E_LIMIT`) do not count. An agent that alternates between two bad findings is therefore treated as correcting one.
- **Dropped is not failed.** A dropped finding does not fail the agent. Only an exhausted final-result retry or a provider failure does (spec section 10). Say if too many drops should fail the run.
- **`max_turns` reached.** The outcome is `max_turns`, with no final result and the findings already stored kept. The caller (4.4) must treat it as not finished, not as complete.
- **The final structured call** sends the earlier tool turns but no tool declarations (ADR 0003 forbids both together). Whether Gemini and the local Ollama model accept tool-call history without declarations is unverified until a live run.
- **Who writes the audit row.** The runtime reports events through `on_event` and writes nothing. Wiring them to `audit_log`, and the budget check before every model call (BR-OR-05), belong to the orchestrator (4.4).

## OQ-16. Choices the Business Rules agent made where the specs were silent (PARTLY RESOLVED 2026-12-23)

- **Cites:** `business-rules.md` section 7.16, BR-IN-04, FR-9, `spec.md` section 10.
- **Coverage scope.** Spec section 10 says "an agent-defined file filter". I chose analysed files in Java, SQL, XML, properties and YAML (`SCOPE_LANGUAGES`). JSP, HTML and JavaScript are out, so a rule enforced only in a view template is outside the coverage denominator. **Decided (owner, 2026-12-23): keep Java, SQL, XML, properties and YAML.**
- **No percentage for an empty scope.** An empty scope gives no `coverage_pct` (null) instead of 0% or 100%.
- **`not_examined` is the model's own words.** Only the numbers are computed by the system. A model can leave something out of `not_examined`; the computed coverage is the check on that.
- **Agent identity comes from the task text,** not injected by the runtime, to keep the documented hidden arguments to the two in `mcp-tool-contracts.md`.

## OQ-17. Choices the agent evaluation made where the specs were silent (OPEN, raised 2026-12-23)

- **Cites:** reference-systems.md sections 5 to 7, spec section 19, AGENTS.md section 10.
- **Symbol matches.** Section 5 allows a match by "cites the same symbol". Findings and ground-truth rows carry no symbol field, so only line overlap is proposed. A human can still confirm a match the overlap rule missed by adding a row to `matches.jsonl` by hand.
- **Label key.** Labels are keyed by a hash of claim, payload and evidence, not by finding ID, because IDs restart in every evaluation database. The cost is that a reworded claim needs a new label.
- **ID stability.** Defined as "same evidence lines, same ID" between consecutive runs. Because runs share a snapshot and the matcher reuses IDs, it is near 100% whenever the evidence is unchanged. If you want it measured across separate snapshots, that needs one database per run.
- **Invalid versus stopped.** A provider failure makes the evaluation invalid. A cost ceiling does not: the runs that finished are scored and the report says `stopped`. A model that fails the final schema (`StructuredOutputError`) is scored as a failed run, not invalid.
- **Defaults I chose:** 3 runs (reference-systems.md asks for three), `--max-turns` 40. Neither comes from a document.
- **Not in 3.7:** the injection fixture and its check, and a large-system ground truth.

