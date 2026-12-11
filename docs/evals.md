# Evaluation Harness

**Status:** skeleton, deliverable 1.8 (build-plan Phase 1). Spec section 19 is the plan; `reference-systems.md` defines ground truth and scoring.

## What runs today

`make eval-smoke` makes no model calls and runs in CI. It checks:

| Check | Source | Target |
| --- | --- | --- |
| Seeded bad findings rejected, by one of the expected checks | `evals/datasets/bad_findings.jsonl` (36 rows) | 0 accepted |
| Good findings accepted | `evals/datasets/good_findings.jsonl` (25 rows) | 0 rejected |
| Seeded secrets masked, and reported with the right type | `tests/fixtures/secrets.jsonl` | 100% |
| Benign text left unchanged | `tests/fixtures/benign.jsonl` | 100% |

Each rate prints with a 95% Wilson interval (`evals/stats.py`). With 36 rows, a perfect score still has a lower bound near 0.90; one miss moves the rate a lot.

## Known limits (read before trusting a green run)

- **The validator under test is a stand-in.** `evals/interim_validator.py` maps the `Finding` model's errors to V1 to V7, V9 and V10, and does the V7 evidence check with `findings/evidence.py`. The real validators are deliverable 3.1; the runner then switches to them and the stand-in is deleted. A pass today shows the corpora and the models agree, not that the final validators are right.
- **No replay of recorded agent outputs yet.** There is no agent, ID matcher or renderer to replay through. `FakeLLMClient` (`services/api/llm/fake.py`) is ready for that.
- **V8 and the "inferred but declared" case are not in the corpus** (OQ-10, OQ-11).
- **The injection fixture and retrieval questions are not built yet** (`tests/fixtures/injection/`, Phase 2).
- Both corpora target a tiny synthetic snapshot (`tests/fixtures/tiny/`: one Java class, one SQL schema, one properties file, fake values only). Rows are written in `evals/seed_corpora.py`; `python -m evals.seed_corpora` regenerates the JSONL, and a test fails if the committed files differ (for example after an edit to the fixture moves a line).

## Adding a row

Add a row whenever a real finding is wrongly accepted or rejected (AGENTS.md section 6): add it to `bad_rows()` or `good_rows()` in `evals/seed_corpora.py`, run `uv run python -m evals.seed_corpora`, commit both. Name every check that may reject a bad row in `expected_checks`; where two checks are violated at once, list both.

## Not here

Ground truth, precision and recall, retrieval hit@5, live runs and cost limits arrive with the agents (Phases 2 to 4). Labels are written by a human, never by the model being evaluated.
