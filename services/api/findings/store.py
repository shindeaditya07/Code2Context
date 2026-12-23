"""Persistence for findings: the only code that writes to `finding` (AGENTS.md section 1, rule 2).

Append-only (AGENTS.md section 8): this module inserts findings and evidence and reads them back; it
has no UPDATE or DELETE. A finding's status is never stored as anything but Candidate here; what a
reader sees is derived from the latest `review` row (the overlay), so a finding is Verified only if
the review service wrote a verifying review (BR-P-04, BR-HR-04). The review service is 3.4.

Callers pass an open `AsyncConnection`; the transaction belongs to them. IDs come from
`findings/ids.py` (match-then-mint), never from the caller.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.findings.ids import StoredFinding
from services.api.findings.validators import FindingDraft
from services.api.models.findings import Agent, Evidence

DECISION_STATUS = {
    "under_review": "Under Review",
    "verified": "Verified",
    "rejected": "Rejected",
    "needs_evidence": "Needs Evidence",
}
CONFIDENCE_RANK = {"Unknown": 0, "Guessing": 1, "Likely": 2, "Certain": 3}
MATCHED_ACTION = "finding_matched"


def derive_status(latest_decision: str | None) -> str:
    """The status a reader sees: Candidate until a review exists, then the latest decision."""
    return DECISION_STATUS[latest_decision] if latest_decision else "Candidate"


@dataclass(frozen=True)
class Summary:
    id: str
    agent: str
    kind: str
    claim: str
    confidence: str
    status: str
    evidence_count: int


async def lock_ids(conn: AsyncConnection, snapshot_id: str, agent: Agent) -> None:
    """Serialise ID assignment for one agent in one snapshot until the transaction ends, so two
    concurrent calls cannot mint the same number."""
    key = f"finding-ids:{snapshot_id}:{agent}"
    await conn.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(key, 0))))


async def load_stored(conn: AsyncConnection, snapshot_id: str, agent: Agent) -> list[StoredFinding]:
    """Every finding of this agent in this snapshot, with its evidence, for matching."""
    findings = (
        await conn.execute(
            sa.select(t.finding.c.id, t.finding.c.claim).where(
                t.finding.c.snapshot_id == snapshot_id, t.finding.c.agent == agent
            )
        )
    ).all()
    evidence_rows = (
        await conn.execute(
            sa.select(
                t.evidence.c.finding_id,
                t.evidence.c.file,
                t.evidence.c.start_line,
                t.evidence.c.end_line,
                t.evidence.c.content_hash,
            )
            .join(t.finding, _same_finding())
            .where(t.finding.c.snapshot_id == snapshot_id, t.finding.c.agent == agent)
            .order_by(t.evidence.c.finding_id, t.evidence.c.ordinal)
        )
    ).all()
    by_finding: dict[str, list[Evidence]] = {}
    for row in evidence_rows:
        by_finding.setdefault(row.finding_id, []).append(
            Evidence(
                file=row.file,
                start_line=row.start_line,
                end_line=row.end_line,
                content_hash=row.content_hash,
            )
        )
    return [StoredFinding(f.id, agent, f.claim, tuple(by_finding.get(f.id, ()))) for f in findings]


def _same_finding() -> sa.ColumnElement[bool]:
    return sa.and_(
        t.evidence.c.finding_id == t.finding.c.id,
        t.evidence.c.snapshot_id == t.finding.c.snapshot_id,
    )


async def taken_ids(conn: AsyncConnection, agent_run_id: UUID) -> set[str]:
    """IDs this agent run has already created or matched, so it cannot match one twice (OQ-13)."""
    created = await conn.execute(
        sa.select(t.finding.c.id).where(t.finding.c.agent_run_id == agent_run_id)
    )
    matched = await conn.execute(
        sa.select(t.audit_log.c.detail["finding_id"].astext).where(
            t.audit_log.c.action == MATCHED_ACTION,
            t.audit_log.c.detail["agent_run_id"].astext == str(agent_run_id),
        )
    )
    return {row[0] for row in created} | {row[0] for row in matched}


async def record_match(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    snapshot_id: str,
    agent_run_id: UUID,
    agent: Agent,
    finding_id: str,
    now: Callable[[], datetime],
) -> None:
    """Note that a run matched an existing finding, so `taken_ids` can see it. Nothing else changes:
    an existing finding is never overwritten (BR-HR-04)."""
    await conn.execute(
        sa.insert(t.audit_log).values(
            project_id=project_id,
            at=now(),
            actor=f"agent:{agent}",
            action=MATCHED_ACTION,
            snapshot_id=snapshot_id,
            detail={"agent_run_id": str(agent_run_id), "finding_id": finding_id},
        )
    )


async def insert_finding(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    snapshot_id: str,
    agent_run_id: UUID,
    finding_id: str,
    draft: FindingDraft,
    now: Callable[[], datetime],
    new_id: Callable[[], UUID],
) -> None:
    """Store a validated, ID-assigned finding as Candidate, with its evidence. The only INSERT."""
    await conn.execute(
        sa.insert(t.finding).values(
            id=finding_id,
            project_id=project_id,
            agent=draft.agent,
            agent_version=draft.agent_version,
            snapshot_id=snapshot_id,
            agent_run_id=agent_run_id,
            kind=draft.kind,
            claim=draft.claim,
            confidence=draft.confidence,
            gap=draft.gap,
            missing_input=draft.missing_input,
            status="Candidate",  # BR-P-04: a new finding is always Candidate
            flags=list(draft.flags),
            payload=draft.payload,
            created_at=now(),
        )
    )
    if draft.evidence:
        await conn.execute(
            sa.insert(t.evidence),
            [
                {
                    "evidence_id": new_id(),
                    "finding_id": finding_id,
                    "snapshot_id": snapshot_id,
                    "project_id": project_id,
                    "ordinal": ordinal,
                    "file": item.file,
                    "start_line": item.start_line,
                    "end_line": item.end_line,
                    "content_hash": item.content_hash,
                }
                for ordinal, item in enumerate(draft.evidence)
            ],
        )


async def latest_decisions(conn: AsyncConnection, snapshot_id: str) -> dict[str, str]:
    """Latest review decision per finding in the snapshot (the overlay)."""
    rows = await conn.execute(
        sa.select(t.review.c.finding_id, t.review.c.decision)
        .ext(distinct_on(t.review.c.finding_id))
        .where(t.review.c.snapshot_id == snapshot_id)
        .order_by(t.review.c.finding_id, t.review.c.created_at.desc())
    )
    return {row.finding_id: row.decision for row in rows}


async def list_summaries(
    conn: AsyncConnection,
    snapshot_id: str,
    *,
    agent: str | None,
    kind: str | None,
    status: str | None,
    min_confidence: str | None,
    limit: int,
) -> tuple[list[Summary], bool]:
    """Finding summaries, oldest first by ID, and whether more exist beyond `limit`."""
    count = (
        sa.select(sa.func.count())
        .select_from(t.evidence)
        .where(_same_finding())
        .correlate(t.finding)
        .scalar_subquery()
    )
    query = sa.select(
        t.finding.c.id,
        t.finding.c.agent,
        t.finding.c.kind,
        t.finding.c.claim,
        t.finding.c.confidence,
        count.label("evidence_count"),
    ).where(t.finding.c.snapshot_id == snapshot_id)
    if agent is not None:
        query = query.where(t.finding.c.agent == agent)
    if kind is not None:
        query = query.where(t.finding.c.kind == kind)
    rows = (await conn.execute(query.order_by(t.finding.c.id))).all()
    decisions = await latest_decisions(conn, snapshot_id)
    floor = CONFIDENCE_RANK[min_confidence] if min_confidence else 0
    out: list[Summary] = []
    for row in rows:
        derived = derive_status(decisions.get(row.id))
        if status is not None and derived != status:
            continue
        if CONFIDENCE_RANK[row.confidence] < floor:
            continue
        out.append(
            Summary(
                row.id, row.agent, row.kind, row.claim, row.confidence, derived, row.evidence_count
            )
        )
    return out[:limit], len(out) > limit


async def get_one(
    conn: AsyncConnection, snapshot_id: str, finding_id: str
) -> dict[str, Any] | None:
    """The full finding with its evidence and derived status, or None."""
    row = (
        await conn.execute(
            sa.select(t.finding).where(
                t.finding.c.snapshot_id == snapshot_id, t.finding.c.id == finding_id
            )
        )
    ).first()
    if row is None:
        return None
    evidence_rows = (
        await conn.execute(
            sa.select(t.evidence)
            .where(t.evidence.c.snapshot_id == snapshot_id, t.evidence.c.finding_id == finding_id)
            .order_by(t.evidence.c.ordinal)
        )
    ).all()
    decision = (
        await conn.execute(
            sa.select(t.review.c.decision)
            .where(t.review.c.snapshot_id == snapshot_id, t.review.c.finding_id == finding_id)
            .order_by(t.review.c.created_at.desc())
            .limit(1)
        )
    ).scalar()
    return {
        "id": row.id,
        "agent": row.agent,
        "agent_version": row.agent_version,
        "kind": row.kind,
        "claim": row.claim,
        "confidence": row.confidence,
        "gap": row.gap,
        "missing_input": row.missing_input,
        "evidence": [_evidence_json(e) for e in evidence_rows],
        "status": derive_status(decision),
        "flags": list(row.flags),
        "payload": row.payload,
    }


def _evidence_json(row: Any) -> dict[str, Any]:
    return {
        "file": row.file,
        "start_line": row.start_line,
        "end_line": row.end_line,
        "content_hash": row.content_hash,
    }


def evidence_files(draft: FindingDraft) -> Sequence[str]:
    """Distinct files a finding cites, in order, for the snapshot reader."""
    return list(dict.fromkeys(item.file for item in draft.evidence))
