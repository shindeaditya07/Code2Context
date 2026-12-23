# Agent Runtime

**Spec reference:** `spec.md` sections 9 and 10; build-plan 3.5. **Rules:** BR-P-04, BR-OR-04, BR-OR-05, BR-SEC-01.
**Code:** `services/api/agents/` (`runtime.py`, `toolbox.py`). Tests: `tests/agents/`, `tests/db/test_agent_runtime_stdio.py`.

## What it does

`run_agent(client, toolbox, config, task, result_schema=None, on_event=None)` drives one agent run.

1. The model gets the system prompt, the task, the allowlisted tools and `finish`.
2. Each turn the model calls tools. The loop ends on `finish` or after `max_turns` (outcome `max_turns`, no final result, stored findings kept).
3. If a result schema was given and the run finished, a separate call asks for the final result without tools. The first call never combines tools and a schema (ADR 0003). Bad output is retried once, then raises.

## Safety properties

- **Allowlist.** `McpToolbox.build` keeps only allowlisted tools and fails if one is missing or served twice. A call to any other name is refused with `E_NOT_ALLOWED` and never reaches a server. `finish` is reserved. Review is not an MCP tool, so it cannot be allowlisted; a test asserts that, and that no agent code imports the review module (BR-P-04).
- **Hidden arguments.** `snapshot_id` and `agent_run_id` are removed from the schema the model sees and injected on every call. Values the model supplies for them are discarded.
- **Data blocks.** Every tool result is wrapped as `<tool_result tool="..." status="ok|error">` with `& < >` escaped, and the system prompt ends with a fixed notice that block content is data, not instructions. Results are already masked by the servers, and `MaskingLLMClient` masks again at the model boundary.
- **Prompt hash.** `load_agent_config` hashes the system text the model sees (prompt file plus the data notice) together with the tool descriptions (BR-CC-01).
- **Timeouts and failures.** Each tool call has a timeout (default 60 s). A crash or timeout becomes a fixed `E_UNAVAILABLE` result with no detail.
- **Retries.** A finding rejected with `E_RULE_VIOLATION` comes back to the model as a tool result. The fourth rejection in a row is dropped and reported as an event (OQ-15).

## Not here yet

Budgets and the audit-log write belong to the orchestrator (4.4). The first real agent and its prompt are 3.6. Known limits are in OQ-15.
