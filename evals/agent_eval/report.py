"""Labels in, report out (reference-systems.md sections 5 and 7).

Labels live in `evals/labels/<system>/`: `findings.jsonl` (accepted or not) and `matches.jsonl`
(finding to ground-truth rule). Both are written by a human. A run that failed for a provider
reason is invalid: its report carries no metrics, because the numbers would say nothing about the
agent (spec section 19).
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import AcceptLabel, EvidenceRef, GroundTruthRule, MatchLabel, RunFinding
from .scoring import (
    Rate,
    evidence_validity,
    id_stability,
    mean_and_spread,
    precision,
    propose_matches,
    recall,
)


@dataclass(frozen=True)
class RunData:
    """What one agent run produced, plus what it cost."""

    findings: list[RunFinding]
    cost_inr: float
    minutes: float
    status: str  # finished | max_turns
    coverage_pct: float | None


def load_jsonl[T](path: Path, build: Callable[[str], T]) -> list[T]:
    if not path.is_file():
        return []
    return [build(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_ground_truth(path: Path) -> list[GroundTruthRule]:
    return load_jsonl(path, GroundTruthRule.model_validate_json)


def load_accept_labels(path: Path) -> dict[str, AcceptLabel]:
    return {label.finding_key: label for label in load_jsonl(path, AcceptLabel.model_validate_json)}


def load_match_labels(path: Path) -> list[MatchLabel]:
    return load_jsonl(path, MatchLabel.model_validate_json)


def _rates(values: Sequence[Rate]) -> dict[str, Any]:
    return mean_and_spread([v.value for v in values if v.value is not None])


def build_report(
    *,
    agent: str,
    agent_version: str,
    prompt_hash: str,
    model: str,
    rules_version: str,
    system: str,
    snapshot: str,
    rules: Sequence[GroundTruthRule],
    runs: Sequence[RunData],
    accept_labels: dict[str, AcceptLabel],
    matches: Sequence[MatchLabel],
    verify: Callable[[EvidenceRef], bool],
    invalid_reason: str | None = None,
) -> dict[str, Any]:
    header: dict[str, Any] = {
        "agent": agent,
        "agent_version": agent_version,
        "prompt_hash": prompt_hash,
        "model": model,
        "rules_version": rules_version,
        "system": system,
        "snapshot": snapshot,
        "runs": len(runs),
    }
    if invalid_reason is not None:
        return {**header, "invalid": True, "invalid_reason": invalid_reason}
    per_run_precision = [precision(r.findings, accept_labels) for r in runs]
    per_run_recall = [recall(rules, r.findings, matches) for r in runs]
    validity = [evidence_validity(r.findings, verify) for r in runs]
    valid_refs = sum(v.successes for v in validity)
    all_refs = sum(v.total for v in validity)
    stability = [id_stability(a.findings, b.findings) for a, b in zip(runs, runs[1:], strict=False)]
    unlabelled = sum(unlabelled for _, unlabelled in per_run_precision)
    proposals = [propose_matches(rules, r.findings) for r in runs]
    confirmed = {(m.gt_id, m.finding_key) for m in matches}
    return {
        **header,
        "invalid": False,
        "precision": {
            **_rates([rate for rate, _ in per_run_precision]),
            "labelled": [rate.as_json() for rate, _ in per_run_precision],
            "unlabelled_findings": unlabelled,
        },
        "recall": {
            **_rates(per_run_recall),
            "ground_truth": len(rules),
            "per_run": [rate.as_json() for rate in per_run_recall],
        },
        "evidence_validity": Rate(valid_refs, all_refs).as_json(),
        "id_stability": [rate.as_json() for rate in stability],
        "findings_per_run": [len(r.findings) for r in runs],
        "unreviewed_match_proposals": sum(
            1 for run in proposals for p in run if (p.gt_id, p.finding_key) not in confirmed
        ),
        "coverage_pct": [r.coverage_pct for r in runs],
        "status_per_run": [r.status for r in runs],
        "cost_inr": round(sum(r.cost_inr for r in runs), 4),
        "minutes": round(sum(r.minutes for r in runs), 2),
    }


def worksheet_rows(
    rules: Sequence[GroundTruthRule],
    runs: Sequence[RunData],
    accept_labels: dict[str, AcceptLabel],
    matches: Sequence[MatchLabel],
) -> list[dict[str, Any]]:
    """What a human still has to decide: findings without an accept label, and match proposals
    without a decision. Every row has an empty `labelled_by`; the harness never fills it."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    decided = {(m.gt_id, m.finding_key) for m in matches}
    for run in runs:
        for f in run.findings:
            if f.key not in accept_labels and f.key not in seen:
                seen.add(f.key)
                rows.append(
                    {
                        "file": "findings.jsonl",
                        "finding_key": f.key,
                        "claim": f.claim,
                        "payload": f.payload,
                        "evidence": [e.model_dump(exclude={"content_hash"}) for e in f.evidence],
                        "accepted": None,
                        "labelled_by": "",
                        "labelled_on": "",
                        "note": "",
                    }
                )
        for p in propose_matches(rules, run.findings):
            if (p.gt_id, p.finding_key) not in decided:
                decided.add((p.gt_id, p.finding_key))
                rows.append(
                    {
                        "file": "matches.jsonl",
                        "gt_id": p.gt_id,
                        "finding_key": p.finding_key,
                        "overlap": p.overlap,
                        "confirmed": None,
                        "labelled_by": "",
                        "labelled_on": "",
                        "note": "",
                    }
                )
    return rows


def write_report(out_dir: Path, report: dict[str, Any], worksheet: list[dict[str, Any]]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{report['agent']}-{report['agent_version']}.json"
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if worksheet:
        lines = "\n".join(json.dumps(row) for row in worksheet)
        (out_dir / "worksheet.jsonl").write_text(lines + "\n", encoding="utf-8")
    return target
