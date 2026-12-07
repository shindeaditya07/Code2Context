# Business Rules Document: Reverse Engineering Application

**Document status:** Draft v0.1
**Last updated:** 2026-12-07
**Owner:** Product / Engineering lead (to be assigned)

---

## 1. Purpose and Scope

### 1.1 Purpose
The application analyzes legacy or undocumented software systems and produces understanding artifacts (knowledge transfer material, architecture views, workflows, rules, risks, and documentation) so that a developer can work safely on a system without prior knowledge of it. Its second purpose is to give developers the understanding and guidance they need to make modernization decisions. The tool does not carry out modernization itself.

### 1.2 In Scope
- Ingesting source code, configuration, database schemas, batch/job definitions, and version-control history from a target system.
- Running specialised analysis agents against that input.
- Producing structured, traceable artifacts with confidence levels.
- Supporting human review, correction, and approval of artifacts.
- Providing modernization guidance: options, trade-offs, risks, and sequencing advice, grounded in the analysed system.

### 1.3 Out of Scope (Initial Release)
- Performing modernization of the target system: rewriting, migrating, refactoring, or generating replacement code.
- Automatically modifying or deploying the target system.
- Producing legally binding statements about what a system must do.
- Runtime or dynamic analysis of production systems (static analysis only in v1).
- Replacing domain experts. The tool assists; it does not certify.

---

## 2. Stakeholders and Users

| Role | Interest | Primary Needs |
|---|---|---|
| Developer joining a legacy project | Fast, safe onboarding | Architecture, code guide, business rules, edge cases |
| Tech lead / architect | Modernization decisions | Architecture, tech debt, modernization advisor, integrations |
| QA engineer | Test coverage | Testing strategy, edge cases, user flows |
| DBA / data engineer | Data understanding | Database discovery, batch inventory |
| DevOps engineer | Delivery pipeline | Deployment and CI/CD agent output |
| Business analyst / domain expert | Validating rules | Business rules document, review workflow |
| Compliance / audit (if applicable) | Traceability | Evidence trail, change history |

---

## 3. Glossary

- **Agent:** A single analysis capability (16 in total, listed in Section 7).
- **Artifact:** Any output the tool produces (document, diagram, table, rule list).
- **Finding:** A single claim made by an agent (e.g., "Order cancellation is blocked after shipment").
- **Evidence:** The specific file, line range, schema object, commit, or job definition that supports a finding.
- **Confidence level:** A rating assigned to each finding (see Section 5).
- **Target system:** The legacy application being analyzed.
- **Reviewer:** A human who confirms, corrects, or rejects a finding.
- **Verified:** A finding that a qualified human reviewer has accepted.

---

## 4. Core Principles

- **BR-P-01 Evidence over assertion.** No finding may be presented without at least one evidence reference, except findings explicitly marked as "Unknown."
- **BR-P-02 Honest uncertainty.** When the tool cannot determine something, it must say so. Silence is not an acceptable substitute for "unknown."
- **BR-P-03 Inference is labelled.** Any statement that goes beyond what the code directly shows must be labelled as inference.
- **BR-P-04 Human authority.** Only a human reviewer can mark a finding as Verified. The tool never self-verifies.
- **BR-P-05 Read-only by default.** The analysis pipeline does not write to the target system's source, database, or infrastructure.
- **BR-P-06 Reproducibility.** The same input snapshot and the same tool version must produce the same set of findings, within stated tolerance for LLM variability.

---

## 5. Confidence Rules

| Level | Label | Meaning | Required Basis |
|---|---|---|---|
| 1 | **Certain** | Directly and unambiguously stated in code, schema, or config | Direct evidence, no interpretation needed |
| 2 | **Likely** | Strong inference from multiple consistent signals | At least two independent evidence references |
| 3 | **Guessing** | Plausible interpretation from partial or indirect signals | At least one evidence reference, with stated gap |
| 4 | **Unknown** | Cannot be determined from available input | Must list what additional input would resolve it |

- **BR-CF-01** Confidence is assigned per finding, not per document or per agent.
- **BR-CF-02** A document in which most findings are "Guessing" must carry a headline warning stating this.
- **BR-CF-03** "Certain" is reserved for statements that a reader can verify by opening the cited evidence. It is not used for statements about business intent. Business intent is at most "Likely" until verified by a human.
- **BR-CF-04** Confidence must be downgraded automatically when the evidence is older than the most recent relevant commit, or when the referenced file no longer exists in the snapshot.

---

## 6. Input Rules

- **BR-IN-01** Every analysis run must record a snapshot identifier (commit hash, archive checksum, or upload timestamp).
- **BR-IN-02** Inputs must be supplied by an authorised user. The tool does not fetch code from external systems without explicit configuration.
- **BR-IN-03** Files that are binary, generated, minified, or vendored are excluded by default and listed in the run report as excluded, with reason.
- **BR-IN-04** Input size limits and chunking rules must be documented per agent. Where an agent cannot see the full input, the output must state the coverage percentage.
- **BR-IN-05** Credentials, connection strings, and secrets found in input must be masked in all outputs and must never be sent to a model provider in cleartext. See Section 11.

---

## 7. Agent Business Rules

Each agent has a defined responsibility, a set of mandatory behaviours, and explicit prohibitions. All agents must follow Sections 4, 5, and 8.

### 7.1 Full KT (Knowledge Transfer)
- **Responsibility:** Produce an onboarding summary covering purpose, main modules, key flows, risks, and open questions.
- **Must:** Reference the other agents' outputs rather than re-deriving them; list the top unknowns.
- **Must not:** Present a summary as a complete understanding of the system without coverage statistics.

### 7.2 Architecture
- **Responsibility:** Identify components, layers, boundaries, and dependencies.
- **Must:** Distinguish detected components from assumed ones; show dependency direction.
- **Must not:** Label a pattern (e.g., "microservices", "MVC") unless the code structure supports it, and must state the basis.

### 7.3 Sequence Diagram
- **Responsibility:** Produce sequence diagrams for the key interactions identified by the user flow and architecture agents.
- **Must:** Cite the call chain (file and function) for every message in a diagram.
- **Must not:** Draw asynchronous or external calls as synchronous unless the code confirms it.

### 7.4 Testing Strategy
- **Responsibility:** Describe existing test coverage and recommend a strategy for characterisation and regression testing.
- **Must:** Report measured coverage where a coverage report exists; state "no coverage data" where it does not.
- **Must not:** Claim a module is "tested" based on the existence of a test file alone.

### 7.5 Edge Cases
- **Responsibility:** Identify boundary conditions, error paths, and unusual inputs visible in the code.
- **Must:** Tag each edge case with the code location that handles or fails to handle it.
- **Must not:** Invent edge cases with no code or data basis; these belong in a separate "hypothetical" section, clearly labelled.

### 7.6 Legacy and Batch Inventory
- **Responsibility:** List batch jobs, scheduled tasks, legacy interfaces, and deprecated code paths.
- **Must:** Include schedule, inputs, outputs, and dependencies for each job where discoverable.
- **Must not:** Mark a job as "unused" without stating the evidence (for example, no references and no schedule entry) and that this is not proof of non-use.

### 7.7 Database Discovery
- **Responsibility:** Map tables, relationships, key constraints, and data ownership.
- **Must:** Distinguish declared foreign keys from implied relationships inferred from naming.
- **Must not:** Expose sample production data. Schema only, unless the user has provided sanitised samples.

### 7.8 User Flow
- **Responsibility:** Describe end-user journeys through the system.
- **Must:** Link each step to a screen, endpoint, or command.
- **Must not:** Describe a flow that has no code path supporting it.

### 7.9 Modernization Advisor
- **Responsibility:** Recommend modernization options with trade-offs.
- **Must:** State assumptions about team size, timeline, and risk tolerance; mark them as assumptions.
- **Must:** Tie each option to the specific architecture, debt, and integration findings it depends on.
- **Must not:** Recommend a full rewrite as a default option. A rewrite recommendation requires an explicit justification in the output.
- **Must not:** Generate migration code, replacement code, or executable migration plans. The output is advisory: options, trade-offs, and sequencing considerations for the developer to decide on.

### 7.10 Tech Debt
- **Responsibility:** Identify and rank technical debt items.
- **Must:** Give each item a severity, a location, and an evidence reference. Ranking rationale must be stated.
- **Must not:** Rank debt using only code-quality metrics; must consider change frequency where git history is available.

### 7.11 Deployment and CI/CD
- **Responsibility:** Describe build, test, and deployment pipelines and their configuration.
- **Must:** List environments and promotion steps as found in configuration files.
- **Must not:** Assume environment names or secrets locations that are not present in the input.

### 7.12 Documentation
- **Responsibility:** Generate or update documentation from the other agents' outputs.
- **Must:** Preserve confidence labels and evidence references in generated text.
- **Must not:** Overwrite existing human-written documentation without a diff and reviewer approval.

### 7.13 Code Guide
- **Responsibility:** Provide a navigation guide to the codebase: where things live, naming conventions, and how to make common changes.
- **Must:** Give paths and symbol names that exist in the snapshot.
- **Must not:** Give change instructions that have not been traced through the code.

### 7.14 Integration
- **Responsibility:** Identify external systems, APIs, message queues, file exchanges, and third-party services.
- **Must:** For each integration, state direction, protocol, data exchanged, and where the configuration lives.
- **Must not:** Assume an integration is live. State whether the code shows it as active, disabled, or commented out.

### 7.15 Git History
- **Responsibility:** Summarise change hotspots, ownership signals, and historical decisions visible in commit history.
- **Must:** Report the analysed commit range and exclusions (for example, merge commits, bulk reformatting).
- **Must not:** Attribute intent to a developer from commit messages alone. Commit messages are "Likely" evidence of intent at best.
- **Must:** Treat author names as personal data (see Section 11).

### 7.16 Business Rules
- **Responsibility:** Extract candidate business rules from validation logic, calculations, state transitions, and configuration.
- **Must:** Express each rule as: condition, action, outcome, and evidence reference. Include the rule's status (Candidate, Verified, Rejected).
- **Must:** Mark every rule "Candidate" until a human reviewer changes it.
- **Must not:** Present a business rule as a requirement. It is a description of what the code does, which may differ from what the business intends.
- **Must not:** Merge two rules that differ in a condition or threshold, even if they look similar.

---

## 8. Output and Documentation Rules

- **BR-OUT-01** Every artifact must include: snapshot ID, agent name and version, generation timestamp, confidence summary, and coverage statement.
- **BR-OUT-02** Every finding must carry an ID (for example, `BR-R-0042`) that remains stable across re-runs where the underlying evidence is unchanged.
- **BR-OUT-03** Diagrams must be generated from structured data, not hand-drawn, so they can be regenerated and diffed.
- **BR-OUT-04** Outputs must be in a machine-readable format (JSON or Markdown with front matter) in addition to any human-readable rendering.
- **BR-OUT-05** Where two agents contradict each other, both findings must be shown with the conflict flagged. The tool must not silently choose one.
- **BR-OUT-06** Generated documents must state clearly that they are AI-produced and require review before use as specifications.

---

## 9. Orchestration Rules

- **BR-OR-01** Agents run in dependency order. Agents that consume other outputs (Full KT, Documentation) run last.
- **BR-OR-02** A failed agent must not fail the whole run. The failure is recorded and the dependent outputs are marked "Incomplete."
- **BR-OR-03** Each run produces a run report listing: agents executed, agents failed, inputs excluded, and total coverage.
- **BR-OR-04** Model calls must be logged with model identifier and prompt version, so outputs can be audited.
- **BR-OR-05** Maximum cost and time budgets must be configurable per run. A run that exceeds its budget stops and reports partial results; it does not continue silently.

---

## 10. Human Review and Approval Rules

- **BR-HR-01** Findings move through the states: Candidate → Under Review → Verified / Rejected / Needs Evidence.
- **BR-HR-02** Only a user with the Reviewer role may set a finding to Verified.
- **BR-HR-03** A reviewer who rejects a finding must record a reason.
- **BR-HR-04** A reviewer's correction is stored as an overlay. The original agent output is never overwritten, so the audit trail remains intact.
- **BR-HR-05** Verified findings are re-checked on each new snapshot. If the underlying evidence has changed, the finding reverts to Candidate with a flag.
- **BR-HR-06** Verification status must be visible on every artifact that cites the finding.

---

## 11. Security, Privacy, and Compliance

- **BR-SEC-01** Secrets, credentials, and tokens found in input are masked before any model call. Masking events are logged (count and type, not value).
- **BR-SEC-02** Personal data in source (test data, sample records, author identities in git history) is handled as personal data. Outputs must not reproduce real personal data.
- **BR-SEC-03** Model provider terms must be checked before any proprietary source code is sent. Where the customer's data-handling terms prohibit this, the tool must support a deployment in which no code leaves the customer's environment.
- **BR-SEC-04** All artifacts are access-controlled to the project's members. Default visibility is private.
- **BR-SEC-05** Retention periods for snapshots, runs, and artifacts must be configurable. Deletion must remove derived artifacts.
- **BR-SEC-06** The tool must not expose its own system prompts or internal configuration through its outputs.
- **BR-SEC-07** Where the target system is subject to regulation (financial, health, or similar), the customer is responsible for confirming that the tool's use is permitted. The tool must display this responsibility in its onboarding.

---

## 12. Quality Rules

- **BR-QA-01** A reference set of at least two known legacy systems (one small, one large) must exist, with expert-verified rules, for regression testing of agent outputs.
- **BR-QA-02** A precision metric (share of findings verified by reviewers) and a recall estimate (share of expert-known rules found) must be tracked per agent.
- **BR-QA-03** Any change to an agent prompt or model version requires a regression run against the reference set before release.
- **BR-QA-04** Hallucination check: a sampled set of evidence references must be automatically verified to exist in the snapshot. Any broken reference fails the run.
- **BR-QA-05** Output must be stable enough for the same finding to be recognised across re-runs (see BR-OUT-02). Measure and report drift.

---

## 13. Change Control

- **BR-CC-01** Each agent has a version number. A change to its prompt, model, or output schema increments the version.
- **BR-CC-02** Changes to this business rules document require sign-off from the Product owner and one Reviewer.
- **BR-CC-03** Each artifact records the versions of the agents and rules document in effect when it was produced.

---

## 14. Open Questions for the Owner

1. Who is the primary reviewer role, and does a business analyst or domain expert exist for each target system?
2. Is the tool intended for internal use, customer use, or both? This changes the security and multi-tenancy rules substantially.
3. Which model providers are approved, and can code leave the customer environment?
4. What is the expected maximum size of a target system (lines of code, number of tables)?
5. What languages and frameworks must be supported in v1 (for example COBOL, Java, .NET, PL/SQL)?
6. Is there an existing reference system with expert-verified rules that can serve as the QA baseline?
7. Should the 16 agents all ship in v1, or should a smaller core set (suggested: Full KT, Architecture, Business Rules, Database Discovery, Integration) be proven first?

---

## 15. Assumptions

- The business rules document describes the rules governing the tool, not the rules of any particular target system.
- The tool is used as an aid to human understanding, not as an authoritative specification.
- The initial deployment is static analysis of source and schema.

---

## 16. Recommendation on Scope

The tool's job ends at understanding and advice. Developers and their teams carry out the modernization, so every modernization output should help them decide and plan, not do the work for them.

Sixteen agents is a large surface for a first release. Each agent needs its own prompt, evaluation set, and output schema. The risk is that all sixteen are mediocre instead of a few being reliable. The recommended path is to ship a core of five agents with the full review and evidence machinery, measure precision against a reference system, and add the rest in order of demonstrated value.
