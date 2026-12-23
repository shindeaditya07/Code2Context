# Reverse Engineering App: Data Contract

**Version:** 1.0 (2026-12-07)
**Source:** `spec.md` v1.0 section 11 and `business-rules.md` (sections 5, 7, 8, 10), with the assumptions listed at the end of this file.

Agents, the artifact renderer and the UI may cite **only fields that exist here**. A claim about anything else is unsupported. The Pydantic models for these shapes are in `services/api/models/` and must match this file field for field. Fixture snapshots and recorded agent outputs are loaded through them, so a fixture that breaks a rule below fails at load time.

## Conventions

| Rule | Detail |
|---|---|
| Timestamps | ISO-8601 in **UTC**, timezone-aware, trailing `Z`. Never naive. |
| Line numbers | 1-based and inclusive. `start_line <= end_line`. |
| Content hash | `sha256:<hex>` of the UTF-8 text of the line range, with CRLF normalized to LF and no trailing newline on the last line. |
| Paths | POSIX separators, relative to the snapshot root, case-sensitive. |
| IDs | `snapshot_id` is `snap_` plus the first 16 hex characters of the snapshot checksum. Finding IDs are `<PREFIX>-<4 or more digits>` (prefixes in section 5 of `spec.md`). All other row IDs are UUIDs. |
| Nullability | A field marked `X \| null` is always present in the JSON, with `null` when it does not apply. Fields are never omitted. |
| Unknown fields | Rejected by the models (`extra="forbid"`), so a typo cannot slip through. |
| Enums | Closed sets. A value outside the set is a validation error. |
| Secrets and personal data | Secrets are masked before any value is stored in a `chunk`, finding, artifact or log (BR-SEC-01). Masking records count and type only. Author names from version control are personal data (BR-SEC-02). |
| Reproducibility | Every stored artifact carries `snapshot_id`, agent version and rules-document version (BR-OUT-01, BR-CC-03). |

## Snapshot

| Field | Type | Notes |
|---|---|---|
| `snapshot_id` | string | Unique. |
| `project_id` | uuid | Every row in the system carries one. |
| `source_kind` | enum | `local_path` \| `archive` \| `git_ref` |
| `source_ref` | string | Commit hash, archive checksum or upload timestamp (BR-IN-01). |
| `checksum` | string | Over the stored file set; equal inputs give equal checksums. |
| `created_at` | UTC timestamp | |
| `file_count` | integer | Every regular file in the input, including excluded ones (`File` rows exist for them). VCS directories and links are not counted. |
| `line_count` | integer | Non-excluded files only. |
| `read_only_path` | string | Location in the read-only snapshot store. |

## File

| Field | Type | Notes |
|---|---|---|
| `snapshot_id` | string | |
| `path` | string | |
| `language` | string \| null | `java`, `sql`, `xml`, `properties`, `yaml` and so on. |
| `line_count` | integer | |
| `content_hash` | string | Whole file. |
| `excluded_reason` | enum \| null | `binary` \| `generated` \| `minified` \| `vendored` \| `data_file` \| `too_large` (BR-IN-03). `null` when analysed. |
| `encoding` | enum \| null | `utf-8` \| `cp1252` \| `latin-1`: how the bytes were decoded (UTF-8 with BOM allowed, then cp1252, then Latin-1). Chosen once at ingest; readers use it and never re-detect. `null` when no text was decoded (OQ-7). |

## Chunk

| Field | Type | Notes |
|---|---|---|
| `chunk_id` | uuid | |
| `snapshot_id`, `file_path` | string | |
| `kind` | enum | `class` \| `method` \| `function` \| `sql_object` \| `window` |
| `symbol` | string \| null | |
| `start_line`, `end_line` | integer | |
| `content_hash` | string | Of the unmasked line range, so evidence still verifies against the snapshot. Re-reading the range from the file reproduces the chunk text exactly, except where masking replaced a secret. |
| `text` | string | Masked (BR-SEC-01). |
| `embedding` | vector | Stored in `pgvector`. |

## Finding

| Field | Type | Notes |
|---|---|---|
| `id` | string | Stable across re-runs (match-then-mint, `spec.md` section 5). |
| `agent` | enum | `business_rules` \| `database_discovery` \| `integration` \| `architecture` \| `full_kt` |
| `agent_version` | string | Semver. |
| `snapshot_id` | string | |
| `kind` | enum | `code_fact` \| `business_intent` \| `inference` |
| `claim` | string | One statement. |
| `confidence` | enum | `Certain` \| `Likely` \| `Guessing` \| `Unknown` |
| `gap` | string \| null | What is missing. Required for `Guessing`. |
| `missing_input` | string \| null | What additional input would resolve it. Required for `Unknown`. |
| `evidence` | array of Evidence | May be empty only when `confidence = Unknown`. |
| `status` | enum | `Candidate` \| `Under Review` \| `Verified` \| `Rejected` \| `Needs Evidence` |
| `flags` | array of enum | `evidence_changed` \| `evidence_missing` \| `conflict` \| `confidence_downgraded` |
| `payload` | object | Agent-specific, see below. |

### Allowed combinations (validated by `create_finding`)

| `confidence` | `evidence` | Other requirements |
|---|---|---|
| `Certain` | at least 1 | `kind = code_fact`. Never `business_intent` or `inference` (BR-CF-03, BR-P-03). |
| `Likely` | at least 2 independent | Different files, or non-overlapping line ranges. |
| `Guessing` | at least 1 | `gap` is non-empty. |
| `Unknown` | any | `missing_input` is non-empty. |

Also: a new finding always has `status = Candidate`, never from the caller: a finding that supplies a `status` is rejected by V8 (BR-P-04). A finding never has a `Verified` status unless a `review` row from a Reviewer exists.

## Evidence

| Field | Type | Notes |
|---|---|---|
| `file` | string | Must exist in the snapshot. |
| `start_line`, `end_line` | integer | Must lie inside the file. |
| `content_hash` | string | Must match the stored text of that range at creation (BR-QA-04). Later mismatch triggers the re-check (BR-CF-04, BR-HR-05). |

## Review (overlay)

| Field | Type | Notes |
|---|---|---|
| `review_id` | uuid | |
| `finding_id` | string | |
| `reviewer` | string | The owner's email in v1. |
| `decision` | enum | `under_review` \| `verified` \| `rejected` \| `needs_evidence` |
| `reason` | string \| null | Required when `decision = rejected` (BR-HR-03). |
| `correction` | object \| null | Corrected claim or payload. The original finding is never edited (BR-HR-04). |
| `created_at` | UTC timestamp | |

## Agent payloads

**`business_rules`:** `{condition, action, outcome, rule_kind}` where `rule_kind` is `validation` \| `calculation` \| `state_transition` \| `configuration`. All three of condition, action and outcome are required and non-empty (section 7.16). Two rules that differ in a condition or threshold are two findings.

**`database_discovery`:** either `{object: "table", name, columns[], primary_key[], declared_foreign_keys[]}` or `{object: "relationship", from_table, from_columns[], to_table, to_columns[], declared: boolean, basis}`. `declared` is mandatory and must be a JSON boolean (section 7.7). Each `declared_foreign_keys` entry is written `col[, col] -> table.col[, col]`, for example `customer_id -> customer.customer_id` or `a, b -> ship.a, b`; a schema-qualified table keeps its dots. Check V11 parses this format.

**`integration`:** `{system, direction: inbound|outbound|both, protocol, data_exchanged, config_location, state: active|disabled|commented_out|unknown}` (section 7.14).

**`architecture`:** `{component, layer, depends_on[], origin: detected|assumed, pattern: string|null, pattern_basis: string|null}`. `pattern_basis` is required when `pattern` is set (section 7.2).

**`full_kt`:** `{section: purpose|modules|flows|risks|open_questions, references[]}` where `references` are finding IDs from other agents (section 7.1).

## AgentRun

| Field | Type | Notes |
|---|---|---|
| `agent_run_id`, `run_id` | uuid | |
| `agent`, `agent_version` | string | |
| `prompt_hash` | string | Hash of the prompt file and tool descriptions. |
| `model` | string | |
| `status` | enum | `pending` \| `running` \| `completed` \| `failed` \| `incomplete` \| `stopped_budget` |
| `coverage_pct` | number \| null | Scope coverage (`spec.md` section 10). |
| `cost_inr` | number | |
| `started_at`, `ended_at` | UTC timestamp \| null | |

## RunReport

| Field | Type | Notes |
|---|---|---|
| `run_id`, `snapshot_id` | string | |
| `agents_executed`, `agents_failed`, `agents_incomplete` | array of string | BR-OR-03 |
| `excluded_inputs` | array of `{path, reason}` | BR-IN-03 |
| `coverage` | object | Per agent and total, with the scope each used. |
| `model_calls` | integer | |
| `cost_inr` | number | |
| `budget` | object | Limits and outcome (`within` \| `stopped_budget`). |
| `masking_events` | array of `{type, count}` | Never values. |
| `rules_version` | string | Version of `business-rules.md` in force. |

## ArtifactHeader (front matter of every rendered artifact)

`snapshot_id`, `agent`, `agent_version`, `generated_at`, `confidence_summary` (counts per level), `coverage_statement`, `rules_version`, `ai_produced_notice` (fixed text, BR-OUT-06), `headline_warning` (set when more than 50% of findings are `Guessing`, BR-CF-02).

## Assumptions to confirm

These are my reading of the business rules where they are silent. Change them here before the models are written.

- **A1. "Most findings are Guessing" means more than 50% of the findings in that artifact** (BR-CF-02).
- **A2. "Independent" evidence for `Likely`** means different files, or non-overlapping line ranges in one file (business rules section 5).
- **A3. `kind` and `confidence` are separate fields.** The rules mix them (BR-CF-03 ties confidence to business intent), so the model keeps both and validates the combination.
- **A4. Coverage is lines returned to the agent over lines in its scope.** "Returned" is not "understood"; artifacts say so.
- **A5. Line-range hashes normalize CRLF to LF** so Windows checkouts and Linux CI produce the same hashes.
