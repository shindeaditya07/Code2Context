"""Pure scoring of an agent evaluation (reference-systems.md section 5, spec section 19).

Precision and recall use only human labels. The harness proposes matches by line overlap and a
human confirms them; an unconfirmed proposal counts for nothing. Every rate carries a Wilson
interval and the number of rows behind it, because small counts are noisy.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean
from typing import Any

from evals.stats import wilson_interval

from .models import AcceptLabel, EvidenceRef, GroundTruthRule, MatchLabel, RunFinding

OVERLAP_THRESHOLD = 0.5  # reference-systems.md section 5, condition 1


@dataclass(frozen=True)
class Proposal:
    gt_id: str
    finding_id: str
    finding_key: str
    overlap: float


@dataclass(frozen=True)
class Rate:
    successes: int
    total: int

    @property
    def value(self) -> float | None:
        return None if self.total == 0 else self.successes / self.total

    def as_json(self) -> dict[str, Any]:
        low, high = wilson_interval(self.successes, self.total)
        return {
            "successes": self.successes,
            "total": self.total,
            "value": None if self.value is None else round(self.value, 4),
            "wilson_95": [round(low, 3), round(high, 3)],
        }


def overlap_fraction(rule: GroundTruthRule, finding: RunFinding) -> float:
    """Share of the rule's cited lines that the finding's evidence also cites (same file)."""
    total = covered = 0
    for span in rule.evidence:
        lines = set(range(span.start_line, span.end_line + 1))
        cited: set[int] = set()
        for ref in finding.evidence:
            if ref.file == span.file:
                cited |= set(range(ref.start_line, ref.end_line + 1))
        total += len(lines)
        covered += len(lines & cited)
    return covered / total if total else 0.0


def propose_matches(
    rules: Sequence[GroundTruthRule], findings: Sequence[RunFinding]
) -> list[Proposal]:
    """Candidate pairs for a human to confirm. The "same symbol" route of the reference-systems
    file is not proposed: findings carry no symbol (OQ-17)."""
    found = [
        Proposal(rule.id, f.id, f.key, round(fraction, 3))
        for rule in rules
        for f in findings
        if (fraction := overlap_fraction(rule, f)) >= OVERLAP_THRESHOLD
    ]
    return sorted(found, key=lambda p: (p.gt_id, -p.overlap, p.finding_id))


def precision(
    findings: Sequence[RunFinding], labels: Mapping[str, AcceptLabel]
) -> tuple[Rate, int]:
    """(accepted over labelled, number of findings with no label yet)."""
    labelled = [labels[f.key] for f in findings if f.key in labels]
    accepted = sum(1 for label in labelled if label.accepted)
    return Rate(accepted, len(labelled)), len(findings) - len(labelled)


def recall(
    rules: Sequence[GroundTruthRule],
    findings: Sequence[RunFinding],
    matches: Sequence[MatchLabel],
) -> Rate:
    """Ground-truth rules with at least one human-confirmed finding in this run, over all rules."""
    keys = {f.key for f in findings}
    found = {m.gt_id for m in matches if m.confirmed and m.finding_key in keys}
    return Rate(sum(1 for rule in rules if rule.id in found), len(rules))


def evidence_validity(
    findings: Sequence[RunFinding], verify: Callable[[EvidenceRef], bool]
) -> Rate:
    """Share of evidence references that resolve against the snapshot (BR-QA-04). Must be 100%."""
    refs = [ref for f in findings for ref in f.evidence]
    return Rate(sum(1 for ref in refs if verify(ref)), len(refs))


def id_stability(first: Sequence[RunFinding], second: Sequence[RunFinding]) -> Rate:
    """Of the evidence signatures present in both runs, the share that kept the same finding ID
    (spec section 19). Findings with no evidence have no signature and are not counted."""
    ids_first = {f.signature: f.id for f in first if f.signature}
    shared = [f for f in second if f.signature in ids_first]
    return Rate(sum(1 for f in shared if ids_first[f.signature] == f.id), len(shared))


def mean_and_spread(values: Sequence[float]) -> dict[str, float | None]:
    """Mean and spread (max minus min) over runs; a single run has spread 0."""
    if not values:
        return {"mean": None, "spread": None}
    return {"mean": round(fmean(values), 4), "spread": round(max(values) - min(values), 4)}
