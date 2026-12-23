"""`make eval-score`: score saved runs against the labels as they are now (build-plan 3.7).

After a live run, a human fills in the worksheet and appends the decisions to
`evals/labels/<system>/`. This command rebuilds the report from the saved runs (`runs.json`) and
those labels, with no model call and no cost. The run's evidence checks are reused as they were at
run time. Run it again after each batch of labels.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .report import (
    RUNS_FILE,
    load_accept_labels,
    load_ground_truth,
    load_match_labels,
    load_runs,
    rescore,
)

ROOT = Path(__file__).resolve().parents[2]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score saved evaluation runs with current labels.")
    parser.add_argument("results_dir", type=Path, help="evals/results/<date>-<run-id>")
    args = parser.parse_args(argv)
    saved = args.results_dir / RUNS_FILE
    if not saved.is_file():
        print(f"FAIL: {saved} not found (an invalid run saves nothing to score)")
        return 2
    system = load_runs(saved)[0]["system"]
    rules = load_ground_truth(ROOT / "evals" / "datasets" / system / "ground_truth.jsonl")
    labels = ROOT / "evals" / "labels" / system
    report = rescore(
        args.results_dir,
        rules,
        load_accept_labels(labels / "findings.jsonl"),
        load_match_labels(labels / "matches.jsonl"),
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
