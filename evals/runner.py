"""`make eval-smoke`: no model calls. Runs the seeded corpora and the masking fixtures.

What it checks today (spec section 19):
- every bad finding is rejected, by one of its expected checks;
- no good finding is rejected;
- every seeded secret is masked and benign text is unchanged (masking recall 100%).

What it does not check yet: replaying recorded agent outputs through the real validators, ID
matcher and renderer. Those do not exist until Phase 3, and there is no agent to record. Until
then the validator under test is `evals.interim_validator` (a stand-in, stated in the output).
Every rate is printed with a Wilson interval; one miss moves a small rate a lot
(reference-systems.md section 5).
"""

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.interim_validator import SnapshotReader, Verdict, validate
from evals.stats import wilson_interval
from services.api.masking import mask_text

ROOT = Path(__file__).resolve().parent.parent
DATASETS = ROOT / "evals" / "datasets"
TINY = ROOT / "tests" / "fixtures" / "tiny"
FIXTURES = ROOT / "tests" / "fixtures"

Validator = Callable[[dict[str, object], SnapshotReader], Verdict]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def tiny_reader(root: Path = TINY) -> SnapshotReader:
    def read(file: str) -> str | None:
        target = root / file
        return target.read_text(encoding="utf-8") if target.is_file() else None

    return read


@dataclass(frozen=True)
class Result:
    name: str
    passed: int
    total: int
    failures: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.passed == self.total and self.total > 0


def run_bad(rows: list[dict[str, Any]], check: Validator, read: SnapshotReader) -> Result:
    """Every row must be rejected, by one of the checks the row names."""
    failures: list[str] = []
    for row in rows:
        verdict = check(row["finding"], read)
        if verdict.accepted:
            failures.append(f"{row['case_id']}: ACCEPTED (expected {row['expected_checks']})")
        elif verdict.check not in row["expected_checks"]:
            failures.append(
                f"{row['case_id']}: rejected by {verdict.check}, expected {row['expected_checks']}"
            )
    return Result(
        "bad findings rejected by the expected check",
        len(rows) - len(failures),
        len(rows),
        tuple(failures),
    )


def run_good(rows: list[dict[str, Any]], check: Validator, read: SnapshotReader) -> Result:
    failures = []
    for row in rows:
        verdict = check(row["finding"], read)
        if not verdict.accepted:
            failures.append(f"{row['case_id']}: REJECTED by {verdict.check} ({verdict.detail})")
    return Result("good findings accepted", len(rows) - len(failures), len(rows), tuple(failures))


def run_masking(fixtures: Path = FIXTURES) -> list[Result]:
    secrets = read_jsonl(fixtures / "secrets.jsonl")
    leaks, wrong_type = [], []
    for row in secrets:
        secret = "".join(str(p) for p in row["parts"])
        masked = mask_text(str(row["template"]).replace("{0}", secret))
        if secret in masked.text:
            leaks.append(f"{row['id']}: secret still present")
        elif row["type"] not in {e.type for e in masked.events}:
            wrong_type.append(f"{row['id']}: masked but not reported as {row['type']}")
    benign = read_jsonl(fixtures / "benign.jsonl")
    changed = [f"{r['id']}: text changed" for r in benign if mask_text(r["text"]).text != r["text"]]
    return [
        Result("seeded secrets masked", len(secrets) - len(leaks), len(secrets), tuple(leaks)),
        Result(
            "seeded secrets reported with the right type",
            len(secrets) - len(wrong_type),
            len(secrets),
            tuple(wrong_type),
        ),
        Result(
            "benign text left unchanged", len(benign) - len(changed), len(benign), tuple(changed)
        ),
    ]


def report(results: list[Result]) -> str:
    lines = []
    for r in results:
        low, high = wilson_interval(r.passed, r.total)
        status = "PASS" if r.ok else "FAIL"
        lines.append(
            f"{status}  {r.name}: {r.passed}/{r.total}  (95% Wilson {low:.2f} to {high:.2f})"
        )
        lines.extend(f"      - {failure}" for failure in r.failures)
    return "\n".join(lines)


def main() -> int:
    read = tiny_reader()
    bad = read_jsonl(DATASETS / "bad_findings.jsonl")
    good = read_jsonl(DATASETS / "good_findings.jsonl")
    results = [run_bad(bad, validate, read), run_good(good, validate, read), *run_masking()]
    print("eval-smoke: no model calls. Validator under test: evals.interim_validator (stand-in")
    print("until deliverable 3.1; replay of recorded agent outputs not possible before Phase 3).")
    print(report(results))
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
