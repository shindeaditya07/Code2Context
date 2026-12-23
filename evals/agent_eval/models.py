"""Rows of the agent evaluation: ground truth, findings as stored, and the human labels.

Labels are written by a human (AGENTS.md section 10). The harness only proposes; a row with an empty
`labelled_by` is refused, so a label cannot be produced by the model under test or by this code.
"""

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Span(_Strict):
    file: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class EvidenceRef(_Strict):
    file: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    content_hash: str


class GroundTruthRule(BaseModel):
    """A row of evals/datasets/<system>/ground_truth.jsonl (extra labelling fields are ignored)."""

    model_config = ConfigDict(extra="ignore", frozen=True)
    id: str
    kind: str
    title: str
    condition: str
    action: str
    outcome: str
    evidence: list[Span] = Field(min_length=1)
    labelled_by: str = Field(min_length=1)  # an unlabelled row is not ground truth


class RunFinding(_Strict):
    """A finding as one agent run produced it (stored or matched to an existing one)."""

    id: str
    kind: str
    claim: str
    confidence: str
    payload: dict[str, Any]
    evidence: list[EvidenceRef]

    @property
    def key(self) -> str:
        """Stable across runs for an unchanged finding, so a human label is reusable. A changed
        claim, payload or evidence is a different finding and needs a new label."""
        canonical = json.dumps(
            {
                "claim": self.claim,
                "payload": self.payload,
                "evidence": sorted(e.model_dump_json() for e in self.evidence),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return "fk:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @property
    def signature(self) -> frozenset[tuple[str, int, int, str]]:
        """The evidence alone: two findings with equal signatures cite the same lines."""
        return frozenset((e.file, e.start_line, e.end_line, e.content_hash) for e in self.evidence)


class MatchLabel(_Strict):
    """A human decision: does this finding express this ground-truth rule, thresholds included?"""

    gt_id: str
    finding_key: str
    confirmed: bool
    labelled_by: str = Field(min_length=1)
    labelled_on: str = Field(min_length=1)
    note: str = ""


class AcceptLabel(_Strict):
    """A human decision: does this finding correctly describe what the code does?"""

    finding_key: str
    accepted: bool
    labelled_by: str = Field(min_length=1)
    labelled_on: str = Field(min_length=1)
    note: str = ""
