# Findings validation

Status: 3.1 (validators V1 to V11), 3.2 (`verify_ref`, match-then-mint IDs) 3.3 (the `findings-store` server) and 3.4 (the review service). The API route that calls it is Phase 5.

Cites: `spec.md` section 11, `data-contract.md` (Finding, Allowed combinations, Agent payloads), OQ-10, OQ-11, OQ-12.

## What exists

- `services/api/findings/validators.py`: one function per check (`check_v1` to `check_v11`), plus `validate_new_finding(raw, snapshot)`, which runs them and raises on the first failure.
- `services/api/findings/errors.py`: `RuleViolation` (code `E_RULE_VIOLATION:<check>`), `CheckUnavailable` (`E_CHECK_UNAVAILABLE`), `InvalidFindingInput` (`E_INVALID_INPUT`).
- `SnapshotAccess` is the only way V7 and V11 reach the snapshot: `read(path)` and `schema()` (the 2.5 DDL extractor, called only when a finding claims something is declared).

## Evidence and IDs (3.2)

- `evidence.verify_ref(ref, read)` returns `ok`, `unsafe_path`, `missing_file`, `range_outside` or `hash_mismatch`. V7 uses it; the re-check (FR-13) will too. It never corrects a reference.
- `ids.assign_id(agent, claim, evidence, stored, taken)` reuses the ID of the best-matching stored finding of the same agent, or mints the next sequential ID for the agent's prefix. Highest evidence score wins, then claim similarity, then the lowest number. How the spec's 80% rule is read, and its limits, are in OQ-13.

## The findings-store server (3.3)

`services/mcp/findings_store.py` exposes `create_finding`, `list_findings` and `get_finding` and nothing else; a stdio test asserts the tool list, so a review or status tool cannot be added silently. Persistence is `services/api/findings/store.py`, the only code that inserts into `finding` and `evidence` (a test enforces both that and the absence of any update or delete).

`create_finding` runs in one transaction: V8, shape, V1 to V6, V9, V10, then the run check (agent, version and `running`), then V7 and V11 against the snapshot, then an advisory lock per snapshot and agent, then match-then-mint. Any failure rolls everything back and leaves one `tool_call_log` row with the error code. A matched finding writes no finding row, only an `audit_log` entry (`finding_matched`) that lets the same run avoid matching it twice (OQ-13).

The status a reader sees is derived from the latest `review` row; the stored status is always `Candidate`.

## The review service (3.4)

`services/api/findings/review.py` is a plain module for the API. It is not an MCP tool and no `services/mcp` file imports it (a test checks both), so no agent can review (BR-P-04, BR-HR-02).

- **Role.** `submit_review` calls `require_reviewer(actor)` itself: only an `Actor` holding the `reviewer` role (the owner, in v1) can record any decision. The API route must still pass the session's real roles.
- **Transitions (BR-HR-01, OQ-14).** Candidate to Under Review; Under Review to Verified, Rejected or Needs Evidence; and any decided finding back to Under Review (reopen: the way out of Needs Evidence and the way to undo a mistake, with every earlier review kept). Everything else is `InvalidTransition`. The table is `review.TRANSITIONS`.
- **Reason (BR-HR-03).** A rejection needs a non-blank reason. The database also enforces it.
- **Overlay (BR-HR-04).** A review is a new `review` row. A correction may change only `claim` and `payload`; the corrected finding is re-validated (V1 to V6, V9, V10, and V7 and V11 when a snapshot is supplied, `CheckUnavailable` if a corrected `declared` claim has none). `effective_view` lays corrections over the original for display; the original is never changed. The database refuses UPDATE and DELETE on `finding`, `evidence` and `review`.
- **Audit.** Every decision writes an `audit_log` row (`review_decision`, actor, finding, decision).
- **Concurrency.** An advisory lock per finding serialises reviews, so two reviewers cannot both take the same step.

## Order and failure behaviour

V8 on the raw submission, then shape, then V1 to V6, V9, V10 (pure), then the payload shape, then V7 and V11 (need the snapshot). The first failure raises; the agent gets one line naming the check and the field, never the submitted values. A check that cannot run raises `CheckUnavailable`: a reader error in V7, an extractor error in V11, or unreadable DDL when a declared key was not found. None of these is ever treated as a pass (invariant 4).

A malformed evidence reference (empty file, `start_line` after `end_line`, hash not `sha256:` plus 64 hex digits) is a V7 violation. Any other shape problem is `InvalidFindingInput`.

## Known limits

- V11 compares columns in order, case-insensitively, against foreign keys the extractor finds. It does not follow views, and it inherits the extractor's limits (`docs/indexing.md`): vendor-only syntax can land in `unreadable`.
- A claim whose target columns the extractor could not resolve (no primary key on the target) does not match.
- `declared_foreign_keys` entries must follow the format in `data-contract.md` (OQ-12, resolved).
- The validators check shape, evidence and declared keys. They cannot tell whether a claim is true: that is the Reviewer's job (BR-P-04).
- A finding with no evidence matches only a stored Unknown finding with an identical claim (case and spacing ignored); a reworded claim is a new finding (OQ-13).
- Matching looks only at findings of the same agent in the same snapshot. Keeping an ID across snapshots is the re-check (FR-13), not built yet.
- Claims and payload text are stored as the agent sent them. Agents only see masked tool output, and everything the server returns is masked again (BR-SEC-01), but a secret an agent wrote into a claim would be stored.
- A cited file that exists but cannot be read gives `E_CHECK_UNAVAILABLE`, not "file missing".
- Review status is the latest review by `created_at`. Two reviews with the same timestamp would be ambiguous; the lock makes that impossible in practice.
- Re-check on a new snapshot (BR-HR-05, FR-13) is not built, and the review table has no decision that returns a finding to Candidate (OQ-14, still open).
