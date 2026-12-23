"""Scoring of the agent evaluation: pure, no model, no database (build-plan 3.7)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.agent_eval.models import (
    AcceptLabel,
    EvidenceRef,
    GroundTruthRule,
    MatchLabel,
    RunFinding,
    Span,
)
from evals.agent_eval.report import (
    RunData,
    build_report,
    load_accept_labels,
    load_ground_truth,
    worksheet_rows,
    write_report,
)
from evals.agent_eval.scoring import (
    Rate,
    evidence_validity,
    id_stability,
    mean_and_spread,
    overlap_fraction,
    precision,
    propose_matches,
    recall,
)

H = "sha256:" + "a" * 64
F = "src/A.java"


def ref(start: int, end: int, file: str = F) -> EvidenceRef:
    return EvidenceRef(file=file, start_line=start, end_line=end, content_hash=H)


def rule(gt: str, start: int, end: int, file: str = F) -> GroundTruthRule:
    return GroundTruthRule(
        id=gt, kind="validation", title="t", condition="c", action="a", outcome="o",
        evidence=[Span(file=file, start_line=start, end_line=end)], labelled_by="Aditya",
    )  # fmt: skip


def finding(fid: str, *refs: EvidenceRef, claim: str = "The code rejects X.") -> RunFinding:
    payload = {"condition": "c", "action": "a", "outcome": "o", "rule_kind": "validation"}
    return RunFinding(
        id=fid,
        kind="code_fact",
        claim=claim,
        confidence="Certain",
        payload=payload,
        evidence=list(refs),
    )


def accept(f: RunFinding, ok: bool) -> AcceptLabel:
    return AcceptLabel(
        finding_key=f.key, accepted=ok, labelled_by="Aditya", labelled_on="2026-12-23"
    )


def confirm(gt: str, f: RunFinding, ok: bool = True) -> MatchLabel:
    return MatchLabel(
        gt_id=gt, finding_key=f.key, confirmed=ok, labelled_by="Aditya", labelled_on="2026-12-23"
    )


def test_overlap_is_the_share_of_the_rules_lines_the_finding_cites() -> None:
    r = rule("GT-1", 10, 19)  # 10 lines
    assert overlap_fraction(r, finding("BR-R-0001", ref(10, 14))) == 0.5
    assert overlap_fraction(r, finding("BR-R-0001", ref(1, 100))) == 1.0
    assert overlap_fraction(r, finding("BR-R-0001", ref(10, 19, "src/B.java"))) == 0.0
    assert overlap_fraction(r, finding("BR-R-0001")) == 0.0  # no evidence, no overlap


def test_proposals_need_half_the_lines_and_are_not_matches_until_a_human_confirms() -> None:
    rules = [rule("GT-1", 10, 19)]
    near, far = finding("BR-R-0001", ref(10, 14)), finding("BR-R-0002", ref(10, 13))
    proposals = propose_matches(rules, [near, far])
    assert [(p.gt_id, p.finding_id, p.overlap) for p in proposals] == [("GT-1", "BR-R-0001", 0.5)]
    assert recall(rules, [near, far], []).successes == 0  # unconfirmed counts for nothing


def test_recall_counts_only_confirmed_matches_to_findings_of_that_run() -> None:
    rules = [rule("GT-1", 1, 5), rule("GT-2", 20, 25), rule("GT-3", 40, 45)]
    a, b = finding("BR-R-0001", ref(1, 5)), finding("BR-R-0002", ref(20, 25))
    other_run = finding("BR-R-0009", ref(40, 45))
    labels = [confirm("GT-1", a), confirm("GT-2", b, ok=False), confirm("GT-3", other_run)]
    rate = recall(rules, [a, b], labels)
    assert (rate.successes, rate.total) == (
        1,
        3,
    )  # GT-2 rejected, GT-3's finding is not in this run


def test_precision_uses_labelled_findings_only_and_counts_the_rest() -> None:
    a, b, c = finding("BR-R-0001", ref(1, 2)), finding("BR-R-0002", ref(3, 4)), finding("BR-R-0003")
    labels = {f.key: accept(f, ok) for f, ok in ((a, True), (b, False))}
    rate, unlabelled = precision([a, b, c], labels)
    assert (rate.successes, rate.total, unlabelled) == (1, 2, 1)
    assert precision([], {})[0].value is None  # no labels: no precision, not 0% and not 100%


def test_a_changed_finding_gets_a_new_key_and_an_unchanged_one_keeps_its_label() -> None:
    a = finding("BR-R-0001", ref(1, 2))
    assert a.key == finding("BR-R-0007", ref(1, 2)).key  # the id is not part of the key
    assert a.key != finding("BR-R-0001", ref(1, 2), claim="The code rejects Y.").key
    assert a.key != finding("BR-R-0001", ref(1, 3)).key


def test_evidence_validity_is_the_share_of_references_that_verify() -> None:
    fs = [finding("BR-R-0001", ref(1, 2), ref(3, 4)), finding("BR-R-0002", ref(9, 9))]
    rate = evidence_validity(fs, lambda r: r.start_line != 9)
    assert (rate.successes, rate.total) == (2, 3)


def test_id_stability_compares_ids_of_findings_citing_the_same_lines() -> None:
    first = [finding("BR-R-0001", ref(1, 2)), finding("BR-R-0002", ref(5, 6)), finding("BR-R-0003")]
    second = [
        finding("BR-R-0001", ref(1, 2)),
        finding("BR-R-0009", ref(5, 6)),
        finding("BR-R-0010", ref(8, 9)),
    ]
    rate = id_stability(first, second)
    assert (rate.successes, rate.total) == (1, 2)  # (8,9) is new, no-evidence findings are skipped


def test_rate_json_has_a_wilson_interval_and_none_for_no_data() -> None:
    assert Rate(16, 20).as_json()["wilson_95"] == [0.584, 0.919]
    assert Rate(0, 0).as_json()["value"] is None
    assert mean_and_spread([0.5, 0.7, 0.6]) == {"mean": 0.6, "spread": 0.2}
    assert mean_and_spread([]) == {"mean": None, "spread": None}


def test_labels_without_a_human_name_are_refused() -> None:
    with pytest.raises(ValidationError):
        AcceptLabel(finding_key="fk:1", accepted=True, labelled_by="", labelled_on="2026-12-23")
    with pytest.raises(ValidationError):
        MatchLabel(
            gt_id="GT-1", finding_key="fk:1", confirmed=True, labelled_by="", labelled_on="x"
        )


def test_ground_truth_without_a_labeller_is_refused(tmp_path: Path) -> None:
    row = {"id": "GT-1", "kind": "validation", "title": "t", "condition": "c", "action": "a",
           "outcome": "o", "evidence": [{"file": F, "start_line": 1, "end_line": 2}],
           "labelled_by": "", "system": "s"}  # fmt: skip
    path = tmp_path / "gt.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_ground_truth(path)


def build(
    runs: list[RunData],
    rules: list[GroundTruthRule],
    labels: dict[str, AcceptLabel],
    matches: list[MatchLabel],
    **kw: object,
) -> dict[str, object]:
    return build_report(
        agent="business_rules", agent_version="0.1.0", prompt_hash="sha256:x", model="m",
        rules_version="0.1", system="s", snapshot="abc", rules=rules, runs=runs,
        accept_labels=labels, matches=matches, verify=lambda r: True, **kw,  # type: ignore[arg-type]
    )  # fmt: skip


def test_report_has_mean_spread_per_run_figures_and_the_unlabelled_count() -> None:
    a, b = finding("BR-R-0001", ref(1, 5)), finding("BR-R-0002", ref(20, 25))
    rules = [rule("GT-1", 1, 5), rule("GT-2", 20, 25)]
    runs = [RunData([a, b], 1.5, 2.0, "finished", 40.0), RunData([a], 1.0, 1.0, "finished", 30.0)]
    report = build(runs, rules, {a.key: accept(a, True)}, [confirm("GT-1", a), confirm("GT-2", b)])
    assert report["invalid"] is False and report["runs"] == 2
    assert report["recall"]["mean"] == 0.75 and report["recall"]["spread"] == 0.5  # type: ignore[index]
    assert report["precision"]["unlabelled_findings"] == 1  # type: ignore[index]
    assert report["cost_inr"] == 2.5 and report["findings_per_run"] == [2, 1]
    assert report["evidence_validity"]["value"] == 1.0  # type: ignore[index]


def test_an_invalid_run_carries_no_metrics() -> None:
    report = build([], [rule("GT-1", 1, 5)], {}, [], invalid_reason="provider failure")
    assert report["invalid"] is True and "precision" not in report and "recall" not in report


def test_the_worksheet_lists_only_what_a_human_has_not_decided_and_never_fills_a_name(
    tmp_path: Path,
) -> None:
    a, b = finding("BR-R-0001", ref(1, 5)), finding("BR-R-0002", ref(20, 25))
    rules = [rule("GT-1", 1, 5)]
    runs = [RunData([a, b], 0, 0, "finished", None), RunData([a, b], 0, 0, "finished", None)]
    rows = worksheet_rows(rules, runs, {a.key: accept(a, True)}, [])
    assert [r["file"] for r in rows] == ["findings.jsonl", "matches.jsonl"]  # b once, one proposal
    assert all(r["labelled_by"] == "" for r in rows)
    out = write_report(tmp_path / "r", build(runs, rules, {}, []), rows)
    assert (
        out.name == "business_rules-0.1.0.json" and (tmp_path / "r" / "worksheet.jsonl").is_file()
    )
    assert load_accept_labels(tmp_path / "missing.jsonl") == {}


def test_saved_runs_are_rescored_with_the_labels_as_they_are_now(tmp_path: Path) -> None:
    from evals.agent_eval.report import load_runs, rescore, save_runs  # noqa: PLC0415

    a, b = finding("BR-R-0001", ref(1, 5)), finding("BR-R-0002", ref(20, 25))
    runs = [RunData([a, b], 1.0, 1.0, "finished", 50.0)]
    header = {
        "agent": "business_rules", "agent_version": "0.1.0", "prompt_hash": "sha256:x",
        "model": "m", "rules_version": "0.1", "system": "s", "snapshot": "abc",
    }  # fmt: skip
    save_runs(tmp_path, header, runs, [ref(20, 25)])  # b's evidence failed at run time
    assert load_runs(tmp_path / "runs.json")[2] == {ref(20, 25)}
    rules = [rule("GT-1", 1, 5)]
    before = rescore(tmp_path, rules, {}, [])
    assert before["precision"]["mean"] is None and before["recall"]["mean"] == 0.0
    assert before["evidence_validity"]["value"] == 0.5  # reused from run time, not recomputed
    after = rescore(tmp_path, rules, {a.key: accept(a, True)}, [confirm("GT-1", a)])
    assert after["precision"]["mean"] == 1.0 and after["recall"]["mean"] == 1.0
    assert (tmp_path / "worksheet.jsonl").is_file()  # b is still unlabelled
