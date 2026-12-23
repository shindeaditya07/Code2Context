# MCP Tool Contracts

**Version:** 1.0 (2026-12-07)
**Spec reference:** `spec.md` sections 2, 6, 7, 8
**Audience:** any coding agent (or human) writing or calling an MCP server tool

---

## 1. Conventions (apply to every tool)

- **Hidden arguments.** Every tool takes `snapshot_id` and `agent_run_id` as required parameters. The orchestrator's MCP wrapper removes them from the schema shown to the model and injects them at call time. The model never supplies them.
- **Masking.** Every text field in every result passes through `mask_text()` as the final step before returning.
- **Coverage logging.** Every tool that returns source lines writes a `tool_call_log` row with the file paths and line ranges returned.
- **Bounds.** List tools default to `limit=50`, maximum 200. When more results exist, the result carries `"truncated": true`.
- **Errors.** Raise a tool error whose message starts with a code: `E_NOT_FOUND`, `E_INVALID_RANGE`, `E_LIMIT`, `E_RULE_VIOLATION:<check>`, `E_UNAVAILABLE` (an unexpected failure; the message is fixed and carries no internal detail), `E_INVALID_INPUT` (the input is not shaped like the tool's schema) and, from `create_finding`, `E_CHECK_UNAVAILABLE` (a validator could not run; the finding is rejected).
- **Results.** Every result includes `snapshot_id`. Line numbers are 1-based and inclusive.
- **Descriptions are prompt text.** The docstring of each tool is shown to the model. Changing it increments the agent version (BR-CC-01).
- **Implementation.** Official Python SDK: `from mcp.server.fastmcp import FastMCP`. One module per server under `services/mcp/` (`code_index.py`, `schema.py`, `findings_store.py`). Run locally with `make mcp-inspect SERVER=<name>`; in the app they run as stdio child processes of the API.

## 2. Server `code-index`

### `list_files(path_prefix=None, language=None, include_excluded=False, limit=50)`

Returns `{files: [{path, language, line_count, excluded_reason|null}], truncated}`.
Excluded files (binary, generated, minified, vendored) appear only when `include_excluded=true` (BR-IN-03).

### `search_code(query, k=8, path_prefix=None, language=None)`

Hybrid keyword plus embedding search. Returns
`{results: [{chunk_id, path, symbol, start_line, end_line, score, text, content_hash}]}`.
`k` maximum is 20. Text is the chunk text, masked.

### `get_file(path, start_line=None, end_line=None)`

Returns `{path, start_line, end_line, total_lines, text, content_hash}`.
Maximum 400 lines per call; larger ranges raise `E_LIMIT`. `content_hash` is the hash of the returned range, so it can be used directly as evidence.

### `get_symbol(name, kind=None)`

Returns `{matches: [{path, kind, signature, start_line, end_line}]}` for classes, methods and functions with that name.

### `grep_code(pattern, path_prefix=None, limit=50)`

Exact or regex match over non-excluded files. Returns `{matches: [{path, line, text}], truncated}`. Used for URLs, queue names, SQL strings and config keys, where exact matching beats semantic search.

## 3. Server `schema`

### `list_tables(limit=50)`

Returns `{tables: [{name, column_count, source_file, start_line}]}`.

### `get_table(name)`

Returns `{name, columns: [{name, type, nullable, primary_key}], declared_foreign_keys: [...], source_file, start_line, end_line, content_hash}`.

### `list_relationships(include_implied=True)`

Returns `{relationships: [{from_table, from_columns, to_table, to_columns, declared: bool, basis}]}`.
`declared=true` only for foreign keys present in DDL. For implied ones, `basis` states the signal (for example, "column name matches primary key of target table").

### `list_objects(kind, limit=50)`

`kind` is one of `view`, `procedure`, `trigger`, `index`, `sequence`. Returns names with source location.

The schema server never returns row data. If the snapshot contains data files, they are excluded at ingest with reason `data_file` (section 7.7).

## 4. Server `findings-store`

### `create_finding(finding)`

Input is the finding schema in `spec.md` section 5, without `id`, `status` or `snapshot_id`.
Runs checks V1 to V11 (`spec.md` section 6). On success returns
`{id, status: "Candidate", matched_existing: bool}`.
On failure raises `E_RULE_VIOLATION:V<n>` with a one-line explanation the agent can act on.

Implementation notes (3.3):
- A finding that matches an existing one (match-then-mint, `spec.md` section 11) returns `matched_existing: true` with the existing ID and its current status, and writes nothing: a stored finding is never overwritten.
- `agent` and `agent_version` must equal those of the agent run, and the run must be `running`; otherwise `E_INVALID_INPUT`. A finding with more than 20 evidence references is `E_LIMIT`.
- Evidence can only cite analysed files: a file excluded at ingest is "not in the snapshot" (V7).
- `status` in `list_findings` and `get_finding` is derived: `Candidate` until a review exists, then the latest review's decision.

### `list_findings(agent=None, kind=None, status=None, min_confidence=None, limit=50)`

Returns finding summaries: `{id, agent, kind, claim, confidence, status, evidence_count}`. Used by Architecture and Full KT to read other agents' output.

### `get_finding(id)`

Returns the full finding with evidence and verification status.

**Not exposed as tools:** `submit_review`, any status change, any delete. These live in the FastAPI review service only (BR-P-04, BR-HR-02, BR-HR-04).

## 5. Agent tool allowlists

| Agent | Allowed tools |
| --- | --- |
| Database Discovery | `schema.*`, `code-index.get_file`, `code-index.search_code`, `findings-store.create_finding` |
| Integration | `code-index.*`, `findings-store.create_finding` |
| Business Rules | `code-index.*`, `schema.get_table`, `findings-store.create_finding` |
| Architecture | `code-index.*`, `schema.list_tables`, `findings-store.*` |
| Full KT | `code-index.get_file`, `code-index.search_code`, `findings-store.list_findings`, `findings-store.get_finding` |

A test asserts that no agent's allowlist contains a tool that writes outside the findings-store.

## 6. Testing a server

1. Unit tests call the tool functions directly with a fixture snapshot.
2. Contract tests start the server over stdio with the official MCP client and check each tool's schema and one result.
3. Manual check: run the server under the MCP Inspector and call each tool once. Record any surprises in `docs/open-questions.md`.
