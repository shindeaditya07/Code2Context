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
