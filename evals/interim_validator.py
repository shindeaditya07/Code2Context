"""Stand-in for the V1 to V10 validators until deliverable 3.1 (`findings/validators.py`).

It reuses what already exists: the `Finding` model's allowed-combination checks (V1 to V6, V9,
V10) and `findings/evidence.py` for V7. It exists so the seeded corpora measure something today.
When 3.1 lands, `evals/runner.py` switches to the real validators and this file is deleted.

Fails closed: anything it cannot classify is reported as rejected with check `UNMAPPED`, which
the runner counts as a mismatch, never as a pass.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from pydantic import ValidationError

from services.api.findings.evidence import hash_range
from services.api.models.findings import Finding

SNAPSHOT_ID = "snap_0000000000000001"  # the tiny fixture; the agent never supplies this
PREFIX = {
    "business_rules": "BR-R",
    "database_discovery": "DB-T",
    "integration": "IN-X",
    "architecture": "AR-C",
    "full_kt": "KT-S",
}

SnapshotReader = Callable[[str], str | None]
"""Returns the text of a snapshot file, or None when it does not exist."""


@dataclass(frozen=True)
class Verdict:
    accepted: bool
    check: str | None = None  # V1..V10, or UNMAPPED; None when accepted
    detail: str = ""


def _classify(error: ValidationError, raw: dict[str, object]) -> Verdict:
    first = error.errors()[0]
    message, loc = str(first["msg"]), tuple(first["loc"])
    check = "UNMAPPED"
    if loc and loc[0] == "evidence":
        check = "V7"  # an evidence reference that is not even well formed cannot resolve
    elif message.startswith("Value error, Certain requires kind"):
        check = "V5" if raw.get("kind") == "business_intent" else "V6"
    elif message.startswith("Value error, Certain requires at least 1"):
        check = "V1"
    elif message.startswith("Value error, Likely requires"):
        check = "V4"
    elif message.startswith("Value error, Guessing requires"):
        check = "V3"
    elif message.startswith("Value error, Unknown requires"):
        check = "V2"
    elif loc and loc[-1] == "declared":
        check = "V10"
    elif raw.get("agent") == "business_rules":
        check = "V9"
    return Verdict(False, check, message)


def _unsafe(path: str) -> bool:
    posix = PurePosixPath(path)
    return posix.is_absolute() or ".." in posix.parts or "\\" in path


def _resolve(finding: Finding, read: SnapshotReader) -> Verdict | None:
    """V7: every evidence reference exists in the snapshot and its hash matches (BR-QA-04)."""
    for item in finding.evidence:
        if _unsafe(item.file):
            return Verdict(False, "V7", "path escapes the snapshot")
        text = read(item.file)
        if text is None:
            return Verdict(False, "V7", "file not in snapshot")
        try:
            actual = hash_range(text, item.start_line, item.end_line)
        except ValueError:
            return Verdict(False, "V7", "line range outside the file")
        if actual != item.content_hash:
            return Verdict(False, "V7", "content hash does not match")
    return None


def validate(raw: dict[str, object], read: SnapshotReader) -> Verdict:
    """What an agent submits (no id, status or snapshot_id) goes in; a verdict comes out."""
    try:
        # BR-P-04: the caller's status is ignored, a new finding is always Candidate.
        candidate = {
            **raw,
            "id": f"{PREFIX.get(str(raw.get('agent')), 'XX-X')}-0001",
            "status": "Candidate",
            "snapshot_id": SNAPSHOT_ID,
            "flags": [],
        }
        finding = Finding.model_validate(candidate)
    except ValidationError as error:
        return _classify(error, raw)
    return _resolve(finding, read) or Verdict(True)
