"""Review service: the state machine, overlay storage and Reviewer-only decisions (build-plan 3.4,
FR-11, BR-HR-01 to BR-HR-04, BR-P-04).

A plain module the API calls; it is not an MCP tool, so no agent can reach it (invariant 3). The
`require_reviewer` check lives here, not only in the route, so a caller that forgets it still fails
(AGENTS.md section 7: verification routes check the role, not just the session).

Overlay, not overwrite (BR-HR-04): a review is a new `review` row. There is no UPDATE path for a
finding's claim, confidence, status or evidence; a correction is stored on the review and the
original stays as the agent wrote it. The status a reader sees is derived from the latest review
(`findings/store.py`).

Pure where possible: the transition table and input checks are plain functions. Only
`submit_review` and `list_reviews` touch the database, through an open `AsyncConnection` whose
transaction belongs to the caller.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.findings import store, validators
from services.api.findings.errors import (
    CheckUnavailable,
    FindingNotFound,
    InvalidFindingInput,
    InvalidReview,
    InvalidTransition,
    NotAReviewer,
    RuleViolation,
)
from services.api.models.findings import Review

REVIEWER_ROLE = "reviewer"
CORRECTABLE_FIELDS = frozenset({"claim", "payload"})  # data-contract.md: Review.correction

# BR-HR-01: Candidate -> Under Review -> Verified / Rejected / Needs Evidence. Anything not listed
# is refused. A decided finding can be reopened to Under Review (OQ-14, owner decision 2026-12-23): it
# is the way out of Needs Evidence once evidence arrives, and the way to undo a mistaken decision
# without editing history; the earlier reviews stay as rows.
TRANSITIONS: dict[str, frozenset[str]] = {
    "Candidate": frozenset({"under_review"}),
    "Under Review": frozenset({"verified", "rejected", "needs_evidence"}),
    "Verified": frozenset({"under_review"}),
    "Rejected": frozenset({"under_review"}),
    "Needs Evidence": frozenset({"under_review"}),
}
REVIEW_ACTION = "review_decision"


@dataclass(frozen=True)
class Actor:
    """Who is acting, as the API resolved from the session. The owner holds the Reviewer role in
    v1 (spec section 6). An agent never has an Actor."""

    email: str
    roles: frozenset[str]


def require_reviewer(actor: Actor) -> None:
    """BR-HR-02: only a user with the Reviewer role records a review decision."""
    if REVIEWER_ROLE not in actor.roles:
        raise NotAReviewer("the Reviewer role is required to review a finding")


def check_transition(status: str, decision: str) -> None:
    """BR-HR-01: refuse a decision the current status does not allow."""
    if decision not in TRANSITIONS.get(status, frozenset()):
        raise InvalidTransition(status, decision)


def effective_view(finding: dict[str, Any], reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """The finding with the latest correction of each field laid over it. The original is not
    changed (a new dict is returned), so a screen can show both side by side (AGENTS.md section 11).
    """
    view = dict(finding)
    for item in reviews:  # oldest first: a later correction wins
        for key, value in (item["correction"] or {}).items():
            view[key] = value
    return view


def validate_correction(
    finding: dict[str, Any],
    correction: dict[str, Any],
    snapshot: validators.SnapshotAccess | None,
) -> None:
    """A correction may change the claim or the payload, and the result must still be a valid
    finding: V1 to V6, V9 and V10 are re-run on the corrected finding, and V7 and V11 when the
    snapshot is supplied. Fails closed: a corrected `declared` claim with no snapshot to check it
    against is unavailable, not accepted."""
    unknown = set(correction) - CORRECTABLE_FIELDS
    if not correction or unknown:
        raise InvalidReview("a correction may change only claim and payload, and not be empty")
    corrected = {**finding, **correction}
    submission = {
        key: corrected[key]
        for key in (
            "agent",
            "agent_version",
            "kind",
            "claim",
            "confidence",
            "gap",
            "missing_input",
            "evidence",
            "flags",
            "payload",
        )
    }
    try:
        draft = validators.validate_submission(submission)
        if snapshot is not None:
            validators.verify_against_snapshot(draft, snapshot)
        elif validators.claims_declared(draft):
            raise CheckUnavailable("V11", "no snapshot to check the corrected declaration against")
    except RuleViolation as error:
        raise InvalidReview(f"the corrected finding breaks {error.violation.check}") from None
    except InvalidFindingInput as error:
        raise InvalidReview(str(error)) from None


async def _lock_finding(conn: AsyncConnection, snapshot_id: str, finding_id: str) -> None:
    key = f"finding-review:{snapshot_id}:{finding_id}"
    await conn.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(key, 0))))


async def submit_review(
    conn: AsyncConnection,
    *,
    actor: Actor,
    snapshot_id: str,
    finding_id: str,
    decision: str,
    reason: str | None,
    correction: dict[str, Any] | None,
    now: Callable[[], datetime],
    new_id: Callable[[], UUID],
    snapshot: validators.SnapshotAccess | None = None,
) -> Review:
    """Record a review decision as a new row and return it.

    Order: role (BR-HR-02), the review's own shape (BR-HR-03), the finding exists, the transition
    (BR-HR-01), the correction. Nothing is written unless every step passes. Raises a `ReviewError`
    subclass, or `CheckUnavailable` when a check cannot run.
    """
    require_reviewer(actor)
    if decision == "rejected" and not (reason or "").strip():
        raise InvalidReview("a rejection requires a reason")  # BR-HR-03
    try:
        review = Review(
            review_id=new_id(),
            finding_id=finding_id,
            reviewer=actor.email,
            decision=decision,
            reason=reason,
            correction=correction,
            created_at=now(),
        )
    except ValidationError as error:
        # BR-HR-03 and the decision enum: field names only, never the submitted values.
        fields = ", ".join(
            sorted({".".join(str(p) for p in e["loc"]) or "review" for e in error.errors()})
        )
        raise InvalidReview(f"invalid review: {fields}") from None
    await _lock_finding(conn, snapshot_id, finding_id)
    found = await store.get_one(conn, snapshot_id, finding_id)
    if found is None:
        raise FindingNotFound(f"finding {finding_id} not found")
    check_transition(found["status"], review.decision)
    if correction is not None:
        validate_correction(found, correction, snapshot)
    project_id = (
        await conn.execute(
            sa.select(t.finding.c.project_id).where(
                t.finding.c.snapshot_id == snapshot_id, t.finding.c.id == finding_id
            )
        )
    ).scalar_one()
    await conn.execute(
        sa.insert(t.review).values(
            review_id=review.review_id,
            finding_id=finding_id,
            snapshot_id=snapshot_id,
            project_id=project_id,
            reviewer=review.reviewer,
            decision=review.decision,
            reason=review.reason,
            correction=review.correction,
            created_at=review.created_at,
        )
    )
    await conn.execute(  # FR-17: every review decision is audited
        sa.insert(t.audit_log).values(
            project_id=project_id,
            at=review.created_at,
            actor=actor.email,
            action=REVIEW_ACTION,
            snapshot_id=snapshot_id,
            detail={"finding_id": finding_id, "decision": review.decision},
        )
    )
    return review


async def list_reviews(
    conn: AsyncConnection, snapshot_id: str, finding_id: str
) -> list[dict[str, Any]]:
    """Every review of a finding, oldest first, for showing the overlay beside the original."""
    rows = await conn.execute(
        sa.select(t.review)
        .where(t.review.c.snapshot_id == snapshot_id, t.review.c.finding_id == finding_id)
        .order_by(t.review.c.created_at, t.review.c.review_id)
    )
    return [
        {
            "review_id": r.review_id,
            "finding_id": r.finding_id,
            "reviewer": r.reviewer,
            "decision": r.decision,
            "reason": r.reason,
            "correction": r.correction,
            "created_at": r.created_at,
        }
        for r in rows
    ]
