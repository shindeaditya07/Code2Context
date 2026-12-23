# Findings validation

Status: 3.1 (validators V1 to V11). Evidence verification beyond V7, ID matching, the findings-store server and the review service arrive in 3.2 to 3.4.

Cites: `spec.md` section 11, `data-contract.md` (Finding, Allowed combinations, Agent payloads), OQ-10, OQ-11, OQ-12.

## What exists

- `services/api/findings/validators.py`: one function per check (`check_v1` to `check_v11`), plus `validate_new_finding(raw, snapshot)`, which runs them and raises on the first failure.
- `services/api/findings/errors.py`: `RuleViolation` (code `E_RULE_VIOLATION:<check>`), `CheckUnavailable` (`E_CHECK_UNAVAILABLE`), `InvalidFindingInput` (`E_INVALID_INPUT`).
- `SnapshotAccess` is the only way V7 and V11 reach the snapshot: `read(path)` and `schema()` (the 2.5 DDL extractor, called only when a finding claims something is declared).

## Order and failure behaviour

V8 on the raw submission, then shape, then V1 to V6, V9, V10 (pure), then the payload shape, then V7 and V11 (need the snapshot). The first failure raises; the agent gets one line naming the check and the field, never the submitted values. A check that cannot run raises `CheckUnavailable`: a reader error in V7, an extractor error in V11, or unreadable DDL when a declared key was not found. None of these is ever treated as a pass (invariant 4).

A malformed evidence reference (empty file, `start_line` after `end_line`, hash not `sha256:` plus 64 hex digits) is a V7 violation. Any other shape problem is `InvalidFindingInput`.

## Known limits

- V11 compares columns in order, case-insensitively, against foreign keys the extractor finds. It does not follow views, and it inherits the extractor's limits (`docs/indexing.md`): vendor-only syntax can land in `unreadable`.
- A claim whose target columns the extractor could not resolve (no primary key on the target) does not match.
- `declared_foreign_keys` entries must follow the format in `data-contract.md` (OQ-12, resolved).
- The validators check shape, evidence and declared keys. They cannot tell whether a claim is true: that is the Reviewer's job (BR-P-04).
