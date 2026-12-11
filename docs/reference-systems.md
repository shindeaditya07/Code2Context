# Reference Systems and Ground Truth

**Version:** 1.0 (2026-12-07)
**Purpose:** defines the test targets and the expert-verified rules used to measure precision and recall (BR-QA-01, BR-QA-02, BR-QA-03).
**Audience:** developer and coding agents working on evaluation or fixtures

Without ground truth, no claim that an agent works can be supported. This file is on the critical path: choose the systems in Phase 1 (deliverable 1.7), not Phase 3.

---

## 1. Selection criteria

| Criterion | Small system | Large system |
| --- | --- | --- |
| Size | About 5,000 to 20,000 lines | At least 200,000 lines and a substantial schema |
| Language | Java plus SQL (v1 scope) | Java plus SQL |
| Content | Real validation, calculation and state-transition logic; a database schema | Many modules, integrations, a large schema |
| Licence | Permissive open source | Permissive open source |
| Stability | Pinned to one commit | Pinned to one commit |
| Documentation | Minimal, so the tool is not just echoing a README | Minimal |

Candidates to evaluate against these criteria (check size and licence at selection time): a well-known open-source Spring sample application for the small system; a large open-source Java ERP or e-commerce platform for the large one. If an organisation-owned system with expert-verified rules exists, use it instead of the large one (business rules section 14, question 6), subject to BR-SEC-03.

## 2. Selected systems

Chosen 2026-12-11 (Phase 1.7). Pins live in `evals/reference_systems.json`; `make fetch-refsys` fetches them into `evals/refsys/` and fails if HEAD differs from the pin. Line counts are Java under `src/main` (non-test) at the pinned commit, counted on 2026-12-11.

| Role | Name | Repository | Pinned commit | Lines of code | Tables | Chosen on |
| --- | --- | --- | --- | --- | --- | --- |
| Small | jpetstore-6 | https://github.com/mybatis/jpetstore-6 | `015a0b4c074eaf139ebcbef9dbe80b99cf2841ae` | 3,983 Java | 13 (HSQLDB schema) | 2026-12-11 |
| Large | killbill | https://github.com/killbill/killbill | `e891cf3acf31b7aab9da27c1a8742b3246beda02` | 147,074 Java | 68 distinct (about 92 `CREATE TABLE` across dialects) | 2026-12-11 |

Both are Apache-2.0. **Known deviations from section 1, accepted by the thread, to be confirmed by the owner:**

- **Small is under the 5,000-line floor** (3,983) and light on rules (about 36 `if`/`throw` sites in main code, so expect roughly 15 to 30 ground-truth rules, not 50). The reason it was chosen is that it has a real declared SQL schema, which the Database agent needs. It is also famous, so a model may have seen it in training and recall on it may read high. Treat results on it as optimistic.
- **Large is under the 200,000-line floor** (147,074 main Java; about 284,000 including tests). It has pure SQL DDL, rich billing, invoicing, proration and overdue state-machine logic, and no Liquibase XML. Apache Fineract (about 600,000 lines) was rejected because its current schema is Liquibase XML, which is outside the v1 Java+SQL scope (spec section 5).
- Considered and rejected: spring-petclinic (1,921 lines, too thin and too well known), Cargo Tracker (7,228 lines, good state transitions but no SQL schema, JPA generates it), FTGO (11,727 lines, no SQL schema in the repository).

The pinned commit hash is the snapshot identifier (BR-IN-01).

## 3. Ground-truth format

One JSONL file per system at `evals/datasets/<system>/ground_truth.jsonl`, one rule per line (same convention as the other eval datasets). Shown pretty-printed here:

```json
{
  "id": "GT-0001",
  "system": "example-store",
  "snapshot": "<commit hash>",
  "kind": "validation",
  "title": "Order cancellation blocked after shipment",
  "condition": "order status is SHIPPED",
  "action": "reject the cancel request",
  "outcome": "error returned; order unchanged",
  "evidence": [{"file": "src/main/java/example/OrderService.java", "start_line": 120, "end_line": 134}],
  "labelled_by": "<name>",
  "labelled_on": "2026-12-07",
  "sampling": "full",
  "notes": ""
}
```

`kind` is one of validation, calculation, state_transition, configuration. `sampling` is `full` or `stratified-sample` (describe the method in `notes`).

Rules for labelling:

- Describe what the code does, not what the business intends (BR-CF-03 applies to ground truth too).
- Two rules that differ in a condition or threshold are two entries (section 7.16).
- Evidence must be verifiable by opening the cited lines; use the same line and hash semantics as `data-contract.md`.
- Record the labelling date and the person who labelled. Never let the model under test write or edit labels.

## 4. Labelling effort

Plan about 15 to 20 minutes per rule (an estimate). Fifty rules on the small system is roughly 12 to 16 hours. For the large system, label a stratified sample of 30 to 50 rules across modules, record the sampling method in `sampling` and `notes`, and report recall as an estimate on that sample.

## 5. Scoring

**Precision (per agent).** A reviewer labels each finding in a sample as accepted (correctly describes what the code does) or rejected. Sample all findings on the small system; sample 100 random findings on the large system. Precision is accepted divided by labelled.

**Recall (per agent).** A finding matches a ground-truth rule when:

1. Its evidence overlaps at least 50% of the ground-truth rule's cited lines, or cites the same symbol, **and**
2. A human confirms that condition, action and outcome agree, including thresholds.

The harness proposes matches automatically; a human confirms them in `evals/labels/<system>/matches.jsonl`. Recall is matched ground-truth rules divided by all ground-truth rules.

**Other metrics reported with every evaluation:** evidence validity (must be 100%), finding-ID stability across two runs, run-to-run variance over three runs (mean and spread), cost and time per run.

## 6. Targets

Proposed initial targets (confirm or change after the first baseline):

| Metric | Target |
| --- | --- |
| Precision, Business Rules agent | At least 70% |
| Precision, Architecture and Database Discovery agents | At least 85% |
| Evidence validity | 100% |
| Finding-ID stability across re-runs with unchanged evidence | At least 90% |
| Retrieval hit@5 | At least 80% |
| Recall | Measure first; set the target after the baseline |

## 7. Report format

`evals/results/<date>-<run-id>/<agent>-<version>.json`:

```json
{
  "agent": "business_rules",
  "agent_version": "0.1.0",
  "system": "example-store",
  "snapshot": "<commit hash>",
  "runs": 3,
  "precision": {"mean": 0.0, "spread": 0.0, "labelled": 0},
  "recall": {"mean": 0.0, "spread": 0.0, "ground_truth": 0},
  "evidence_validity": 1.0,
  "id_stability": 0.0,
  "cost_inr": 0.0,
  "minutes": 0.0
}
```

## 8. Rules for fixtures

- Reference systems are fetched by script at the pinned commit into `evals/refsys/` (via `make fetch-refsys`) and are never committed.
- Ground-truth and match files are committed; they contain short evidence references, not copied source.
- Unit-test fixtures (`tests/fixtures/`) are tiny and synthetic, written for the test, and contain only fake secrets.
