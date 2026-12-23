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

- **The validator under test is the real one.** `evals/runner.py` calls `services/api/findings/validators.py` (3.1) over the tiny fixture, with DDL extraction for V11. The runner reports a rejection by `V1` to `V11`, `E_CHECK_UNAVAILABLE` or `E_INVALID_INPUT`; a bad row passes only if its own expected check fires. The corpora were written before the validators and the validators passed them on the first run, so a pass shows the two agree, not that either is complete: add a row whenever a real finding is wrongly accepted or rejected.
- **No replay of recorded agent outputs yet.** There is no agent, ID matcher or renderer to replay through. `FakeLLMClient` (`services/api/llm/fake.py`) is ready for that.
- **V8 and the "inferred but declared" case are not in the corpus** (OQ-10, OQ-11).
- **The injection fixture is not built yet** (`tests/fixtures/injection/`, Phase 2). Retrieval questions exist as a draft (below).
- Both corpora target a tiny synthetic snapshot (`tests/fixtures/tiny/`: one Java class, one SQL schema, one properties file, fake values only). Rows are written in `evals/seed_corpora.py`; `python -m evals.seed_corpora` regenerates the JSONL, and a test fails if the committed files differ (for example after an edit to the fixture moves a line).

## Adding a row

Add a row whenever a real finding is wrongly accepted or rejected (AGENTS.md section 6): add it to `bad_rows()` or `good_rows()` in `evals/seed_corpora.py`, run `uv run python -m evals.seed_corpora`, commit both. Name every check that may reject a bad row in `expected_checks`; where two checks are violated at once, list both.

## Not here

Ground truth, precision and recall, retrieval hit@5, live runs and cost limits arrive with the agents (Phases 2 to 4). Labels are written by a human, never by the model being evaluated.

## Retrieval hit@5 (`make eval-retrieval`, build-plan 2.6)

`evals/retrieval.py` indexes a reference-system checkout (chunk, mask, embed) inside one database transaction, searches every question in `evals/datasets/retrieval/<system>.jsonl` with `hybrid_search`, and rolls the transaction back. A question is a hit when one of the top 5 chunks overlaps an expected line range in the same file. The rate is printed with a Wilson interval and compared with the 80% target (spec section 19).

- `EMBEDDER=configured` (default) uses the model in settings; a hosted provider also needs `MAX_COST_INR` and a non-zero price, and the run stops when spend passes it. `EMBEDDER=fake` is a hashed vector with no meaning: it checks the wiring and shows what keyword search alone finds. It is never the retrieval figure (spec section 12).
- It refuses to run unless every question has a `labelled_by`, and refuses if an expected range does not exist in the checkout. `make fetch-refsys` first; the database must be migrated.
- **The 20 jpetstore-6 questions were drafted by Claude** from the adopted ground truth and the code, then read and adopted by Aditya Shinde on 2026-12-23 (`labelled_by`, `labelled_on`); the expected ranges were checked against the pinned commit. They are phrased without code identifiers, but the drafter read the code, so they are not blind. Each cites one or two valid answer ranges.
- With 20 questions one miss moves the rate by 5 points, and the Wilson interval at 16/20 still spans about 0.58 to 0.92.
- **Not measured yet:** the real-embedder figure. It needs the local embedding server (`embeddinggemma`, 768 dimensions) or a Gemini key, neither available in the build sandbox.
- First run, fake embedder, draft labels, jpetstore-6 at the pinned commit: 2 of 20 (10%), as expected for keyword-only search on natural-language questions.
