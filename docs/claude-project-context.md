# Reverse Engineering App: Project Context

**Version:** 1.0 (2026-12-07)
**Audience:** Claude (chat and Claude Code), and the developer
**Status:** Draft. Update the "Current status" section at the end of every phase.

---

## Description

The Reverse Engineering App ("RE App") analyses legacy or undocumented software systems (source code, configuration, database schemas, batch definitions, version-control history) and produces evidence-backed understanding artifacts: knowledge-transfer material, architecture views, business rules, integration inventories, and modernization guidance. A developer who has never seen the system should be able to work on it safely after reading them.

The RE App is advisory. It never modernizes anything: no rewriting, migrating, refactoring, or generating replacement code. It never writes to the target system.

## How it works (one paragraph)

Specialised analysis agents read a frozen, read-only snapshot of the target system through MCP servers (code-index, schema, findings-store). Findings enter the system only through the findings-store, which rejects anything that violates the business rules: missing evidence, the wrong confidence level, or an evidence reference that does not exist in the snapshot. Humans review findings. Only a Reviewer can mark a finding Verified. The tool never verifies its own output.

## v1 scope

- Static analysis only. No runtime or production analysis.
- Five agents: Full KT, Architecture, Business Rules, Database Discovery, Integration.
- One language family: Java source plus SQL schemas (assumption; confirm in `spec.md` section 13).
- Internal use, single tenant. Every row still carries a `project_id`.
- Full evidence, confidence and review machinery from `business-rules.md`.

## Six principles that override convenience

1. **Evidence over assertion.** No finding without an evidence reference, unless it is explicitly "Unknown" (BR-P-01).
2. **Honest uncertainty.** If the tool cannot determine something, it says so (BR-P-02).
3. **Inference is labelled.** Anything beyond what the code directly shows is marked as inference (BR-P-03).
4. **Human authority.** Only a Reviewer sets Verified (BR-P-04).
5. **Read-only by default.** The pipeline never writes to the target (BR-P-05).
6. **Reproducibility.** Same snapshot plus same tool version gives the same findings, within a stated tolerance (BR-P-06).

## Document map

| File | Read it when |
| --- | --- |
| `docs/business-rules.md` | Always the highest authority (locked by SHA-256). Any conflict: stop and flag it |
| `docs/spec.md` | You need to know what to build: scope, agents, validation, API, NFRs |
| `docs/data-contract.md` | You are writing a model, a table, a payload or a hash |
| `docs/mcp-tool-contracts.md` | You are writing or calling an MCP server tool |
| `docs/build-plan.md` | You need the phase, its numbered deliverables and its validation command |
| `docs/branching-and-environments.md` | Branches, environments, config, promotion |
| `docs/reference-systems.md` | You are working on evaluation, fixtures or ground truth |
| `docs/runbook.md` | Operating or debugging (written during Phase 6) |
| `docs/open-questions.md` | Something is ambiguous: append it here, do not guess |
| `AGENTS.md` | Before writing any code |

Per-feature docs (auth, ingestion, findings, evals, metrics) are written when each feature is built, not before.

## Working agreement for a coding session

1. Read `AGENTS.md`.
2. Find the current branch in `docs/branching-and-environments.md` and its deliverables in `docs/build-plan.md`.
3. Read only the spec and contract sections that deliverable cites.
4. Write the test first for every business rule the work touches; tag it with the rule ID.
5. Run `make lint`, `make test`, `make rules-check` and the phase's validation command. Report real output.
6. If something is unclear or contradictory, append it to `docs/open-questions.md` and ask.

## Current status

- Phase: 1 (not started)
- Branch: none yet
- Reference systems: jpetstore-6 (small) and killbill (large), pinned in `evals/reference_systems.json`; jpetstore-6 ground truth labelled (21 rules, 2026-12-18); killbill not yet (`reference-systems.md`)
- Open decisions: `spec.md` section 23, `build-plan.md` Open Items

## Glossary

- **Snapshot:** an immutable copy of the target system's input, identified by a commit hash, archive checksum or upload timestamp.
- **Finding:** one claim made by an agent, with confidence and evidence.
- **Evidence:** file, line range and content hash that support a finding.
- **Overlay:** a reviewer's correction stored beside a finding. The original is never edited.
- **MCP server:** a separate process that exposes tools to the agents through the Model Context Protocol.
- **Agent run:** one execution of one agent against one snapshot.
