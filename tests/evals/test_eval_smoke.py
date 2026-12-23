import json
from pathlib import Path

import pytest

from evals import seed_corpora
from evals.runner import (
    DATASETS,
    Verdict,
    read_jsonl,
    run_bad,
    run_good,
    run_masking,
    tiny_snapshot,
    validate,
)
from evals.stats import wilson_interval
from services.api.findings.validators import SnapshotAccess


def accept_all(raw: dict[str, object], snapshot: SnapshotAccess) -> Verdict:
    return Verdict(True)


def reject_all(raw: dict[str, object], snapshot: SnapshotAccess) -> Verdict:
    return Verdict(False, "V1", "always")


def test_committed_corpora_match_the_generator() -> None:
    """If the tiny fixture moves a line, the hashes change and this fails."""
    assert (DATASETS / "bad_findings.jsonl").read_text(encoding="utf-8") == seed_corpora.render(
        seed_corpora.bad_rows()
    )
    assert (DATASETS / "good_findings.jsonl").read_text(encoding="utf-8") == seed_corpora.render(
        seed_corpora.good_rows()
    )


def test_corpora_meet_the_minimum_sizes_and_cover_every_checkable_rule() -> None:
    bad = read_jsonl(DATASETS / "bad_findings.jsonl")
    good = read_jsonl(DATASETS / "good_findings.jsonl")
    assert len(bad) >= 30  # build-plan 1.8
    assert len(good) >= 20
    covered = {check for row in bad for check in row["expected_checks"]}
    # V8 rejects a supplied status (OQ-10); V11 checks declared foreign keys (OQ-11).
    assert covered == {f"V{n}" for n in range(1, 12)}
    assert len({r["case_id"] for r in bad + good}) == len(bad) + len(good)


def test_the_real_corpora_pass_with_the_real_validators() -> None:
    snapshot = tiny_snapshot()
    bad = run_bad(read_jsonl(DATASETS / "bad_findings.jsonl"), validate, snapshot)
    good = run_good(read_jsonl(DATASETS / "good_findings.jsonl"), validate, snapshot)
    assert bad.failures == () and good.failures == ()
    assert all(r.ok for r in run_masking())


def test_a_validator_that_accepts_everything_fails_the_bad_corpus() -> None:
    result = run_bad(read_jsonl(DATASETS / "bad_findings.jsonl"), accept_all, tiny_snapshot())
    assert not result.ok
    assert result.passed == 0


def test_a_validator_that_rejects_everything_fails_the_good_corpus() -> None:
    result = run_good(read_jsonl(DATASETS / "good_findings.jsonl"), reject_all, tiny_snapshot())
    assert not result.ok
    assert result.passed == 0


def test_rejection_by_the_wrong_check_is_a_failure() -> None:
    rows = [{"case_id": "x", "expected_checks": ["V2"], "finding": {}}]
    result = run_bad(rows, reject_all, tiny_snapshot())
    assert result.failures == ("x: rejected by V1, expected ['V2']",)


def test_an_empty_corpus_is_not_a_pass() -> None:
    assert not run_bad([], reject_all, tiny_snapshot()).ok


def test_a_submission_without_the_finding_shape_is_rejected_not_accepted() -> None:
    verdict = validate({"agent": "full_kt", "kind": "code_fact"}, tiny_snapshot())
    assert not verdict.accepted
    assert verdict.check == "E_INVALID_INPUT"


def test_an_unavailable_check_is_a_rejection_never_a_pass() -> None:
    def broken_read(file: str) -> str | None:
        raise OSError("snapshot store down")

    row = read_jsonl(DATASETS / "good_findings.jsonl")[0]["finding"]
    verdict = validate(row, SnapshotAccess(broken_read, tiny_snapshot().schema))
    assert not verdict.accepted
    assert verdict.check == "E_CHECK_UNAVAILABLE"


def test_masking_check_catches_a_leak(tmp_path: Path) -> None:
    (tmp_path / "secrets.jsonl").write_text(
        json.dumps(
            {"id": "plain", "type": "aws_access_key_id", "template": "{0}", "parts": ["hello"]}
        )
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "benign.jsonl").write_text(json.dumps({"id": "b", "text": "int x = 1;"}) + "\n")
    leaked = run_masking(tmp_path)[0]
    assert not leaked.ok and "plain" in leaked.failures[0]


@pytest.mark.parametrize(
    ("successes", "total", "low", "high"),
    [(0, 0, 0.0, 1.0), (36, 36, 0.904, 1.0), (0, 10, 0.0, 0.278), (5, 10, 0.237, 0.763)],
)
def test_wilson_interval_known_values(successes: int, total: int, low: float, high: float) -> None:
    got_low, got_high = wilson_interval(successes, total)
    assert got_low == pytest.approx(low, abs=0.002)
    assert got_high == pytest.approx(high, abs=0.002)


def test_wilson_rejects_impossible_counts() -> None:
    with pytest.raises(ValueError):
        wilson_interval(3, 2)
