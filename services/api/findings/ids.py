"""Stable finding IDs: match-then-mint (spec section 11, FR-8, BR-OUT-02, BR-QA-05).

Pure and synchronous. The caller (the findings-store, 3.3) passes the stored findings it wants to
match against; nothing here reads a database or a clock. LLM wording changes between runs, so an ID
never hashes the claim: a new finding is matched to a stored one of the same agent by evidence, and
claim similarity only breaks ties. Otherwise the next sequential ID for the agent's prefix is
minted.

Reading of "at least 80% of line ranges overlap with identical content hashes" (OQ-13): a new range
matches a stored range when both cite the same file, share at least one line, and carry the same
content hash. Each stored range matches at most one new range. The score is the number of matched
pairs divided by the larger of the two range counts, so a finding that cites many more or fewer
ranges than the stored one does not match. A finding with no evidence never matches (it is minted).
When in doubt this errs toward minting, because two findings wrongly merged lose a finding, and two
wrongly split cost a duplicate the Reviewer can see.
"""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from services.api.models.findings import Agent, Evidence

ID_PREFIX: dict[Agent, str] = {
    "business_rules": "BR-R",
    "database_discovery": "DB-T",
    "integration": "IN-X",
    "architecture": "AR-C",
    "full_kt": "KT-S",
}

MATCH_THRESHOLD = 0.8  # spec section 11: at least 80% of line ranges
_SEQUENCE = re.compile(r"^(?P<prefix>[A-Z]+-[A-Z])-(?P<number>\d{4,})$")
_WORDS = re.compile(r"\w+")


@dataclass(frozen=True)
class StoredFinding:
    """What matching needs from a finding already stored."""

    id: str
    agent: Agent
    claim: str
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Assignment:
    id: str
    matched: bool  # True: an existing ID was reused; False: a new one was minted


def _overlap(a: Evidence, b: Evidence) -> bool:
    return a.file == b.file and a.start_line <= b.end_line and b.start_line <= a.end_line


def evidence_overlap(new: Sequence[Evidence], stored: Sequence[Evidence]) -> float:
    """Share of line ranges that match between two evidence lists, 0.0 to 1.0 (see module doc)."""
    if not new or not stored:
        return 0.0
    free = list(stored)
    pairs = 0
    for item in new:
        for candidate in free:
            if item.content_hash == candidate.content_hash and _overlap(item, candidate):
                free.remove(candidate)
                pairs += 1
                break
    return pairs / max(len(new), len(stored))


def claim_similarity(a: str, b: str) -> float:
    """Word-set overlap (Jaccard) of two claims, case-insensitive. Only ever a tie-breaker."""
    first, second = set(_WORDS.findall(a.lower())), set(_WORDS.findall(b.lower()))
    union = first | second
    return len(first & second) / len(union) if union else 0.0


def _number(finding_id: str) -> int:
    found = _SEQUENCE.match(finding_id)
    return int(found.group("number")) if found else -1


def next_id(agent: Agent, ids: Iterable[str]) -> str:
    """The next sequential ID for the agent's prefix, after every ID given (stored or taken)."""
    prefix = ID_PREFIX[agent]
    highest = max(
        (_number(i) for i in ids if i.startswith(prefix + "-")),
        default=0,
    )
    return f"{prefix}-{highest + 1:04d}"


def assign_id(
    agent: Agent,
    claim: str,
    evidence: Sequence[Evidence],
    stored: Iterable[StoredFinding],
    taken: Collection[str] = (),
) -> Assignment:
    """Reuse the ID of the best-matching stored finding of the same agent, or mint the next one.

    `taken` holds IDs already assigned during the current run. A stored finding in it is not
    matched again (OQ-13): two findings in one run that cite the same lines, such as two rules that
    differ only in a threshold, must not collapse into one. Candidates must score at least
    `MATCH_THRESHOLD`; the highest evidence score wins, then claim similarity, then the lowest
    sequence number, so the result is deterministic given the stored findings.
    """
    stored = list(stored)
    candidates = []
    for finding in stored:
        if finding.agent != agent or finding.id in taken:
            continue
        score = evidence_overlap(evidence, finding.evidence)
        if score >= MATCH_THRESHOLD:
            candidates.append((score, claim_similarity(claim, finding.claim), finding))
    if candidates:
        best = min(candidates, key=lambda c: (-c[0], -c[1], _number(c[2].id), c[2].id))
        return Assignment(best[2].id, True)
    return Assignment(next_id(agent, [*(f.id for f in stored), *taken]), False)
