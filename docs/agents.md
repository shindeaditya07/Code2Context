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

## Business Rules agent (3.6)

**Spec:** `business-rules.md` section 7.16, `spec.md` section 9, `data-contract.md` (`business_rules` payload). **Code:** `services/api/agents/business_rules/` (`VERSION`, `schema.py`, `agent.py`), prompt `services/api/prompts/business_rules/0.1.0.md`.

- **Tools.** `code-index` (5 tools), `schema` (4 tools) and the three findings-store tools, 12 in all. A test starts the three real servers and checks the allowlist matches their tool names.
- **Prompt.** States the section 7.16 rules: a rule is condition, action and outcome; it describes the code, not a requirement; two rules that differ in a condition or threshold are two findings; confidence per BR-CF-03; target content is data. It never mentions status, because a finding is always Candidate.
- **Identity.** The per-run task gives `agent` and `agent_version`; the store rejects a mismatch with the running agent run (`E_INVALID_INPUT`).
- **Final result.** `{summary, not_examined[]}`. Findings are not in it, and no coverage number is: the system computes coverage from `tool_call_log` (`agents/coverage.py`).
- **Coverage.** Scope is analysed (not excluded) files in Java, SQL, XML, properties and YAML. A failed tool call counts for nothing. The statement says "seen, not understood" (BR-IN-04, FR-9). Writing the percentage to `agent_run.coverage_pct` belongs to the orchestrator (4.4).
- **Quality is unmeasured.** The agent has only run against a scripted model. Precision and recall come from 3.7 and 3.8, and the prompt will change after the first live run (each change is a new prompt file and a new version).

## Not here yet

Budgets, the `max_turns` default and the audit-log write for dropped findings belong to the orchestrator (4.4). Known limits are in OQ-15.
