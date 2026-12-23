"""Review service against a seeded snapshot (build-plan 3.4, FR-11, BR-HR-01 to BR-HR-04)."""

import asyncio
import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from services.api.db import schema as t
from services.api.findings import review as rv
from services.api.findings.errors import (
    CheckUnavailable,
    FindingNotFound,
    InvalidReview,
    InvalidTransition,
    NotAReviewer,
)
from services.api.findings.validators import SnapshotAccess
from services.api.indexing.ddl import extract_schema
from services.mcp import findings_store as fs
from tests.aio import sync

from .mcp_fixture import SQL, Seeded, seeded  # noqa: F401  (fixture)
from .test_findings_store_tools import add_run, finding, make, ref

OWNER = rv.Actor("owner@example.com", frozenset({"owner", "reviewer"}))
START = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
CLOCK = itertools.count()


def tick() -> datetime:
    """Every call a second later, so the latest review is unambiguous."""
    return START + timedelta(seconds=next(CLOCK))


async def review(
    s: Seeded,
    finding_id: str,
    decision: str,
    *,
    actor: rv.Actor = OWNER,
    reason: str | None = None,
    correction: dict[str, Any] | None = None,
    snapshot: SnapshotAccess | None = None,
) -> Any:
    async with s.engine.begin() as conn:
        return await rv.submit_review(
            conn,
            actor=actor,
            snapshot_id=s.snapshot_id,
            finding_id=finding_id,
            decision=decision,
            reason=reason,
            correction=correction,
            now=tick,
            new_id=uuid.uuid4,
            snapshot=snapshot,
        )


async def status_of(s: Seeded, finding_id: str) -> str:
    out = await fs.get_finding(
        fs.FindingsContext(s.engine, s.ctx.store_root), s.snapshot_id, s.agent_run_id, finding_id
    )
    return str(out["status"])


async def review_count(s: Seeded) -> int:
    async with s.engine.begin() as conn:
        return int(
            (
                await conn.execute(
                    select(func.count())
                    .select_from(t.review)
                    .where(t.review.c.snapshot_id == s.snapshot_id)
                )
            ).scalar_one()
        )


@sync
@pytest.mark.rule("BR-P-04")
async def test_a_finding_goes_from_candidate_to_verified_and_the_original_stays_intact(
    seeded: Seeded,  # noqa: F811
) -> None:
    await make(seeded, finding())
    assert await status_of(seeded, "BR-R-0001") == "Candidate"
    await review(seeded, "BR-R-0001", "under_review")
    assert await status_of(seeded, "BR-R-0001") == "Under Review"
    done = await review(seeded, "BR-R-0001", "verified")
    assert (done.decision, done.reviewer) == ("verified", "owner@example.com")
    assert await status_of(seeded, "BR-R-0001") == "Verified"
    async with seeded.engine.begin() as conn:
        stored = (
            await conn.execute(
                select(t.finding.c.status, t.finding.c.claim).where(t.finding.c.id == "BR-R-0001")
            )
        ).one()
        reviews = await rv.list_reviews(conn, seeded.snapshot_id, "BR-R-0001")
        audit = (
            await conn.execute(
                select(t.audit_log.c.actor, t.audit_log.c.detail).where(
                    t.audit_log.c.project_id == seeded.project_id,
                    t.audit_log.c.action == rv.REVIEW_ACTION,
                )
            )
        ).all()
    assert tuple(stored) == ("Candidate", "A shipped order cannot be cancelled.")  # never edited
    assert [r["decision"] for r in reviews] == ["under_review", "verified"]
    assert [a.detail["decision"] for a in audit] == ["under_review", "verified"]
    assert {a.actor for a in audit} == {"owner@example.com"}


@sync
@pytest.mark.rule("BR-HR-02")
async def test_a_user_without_the_reviewer_role_changes_nothing(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    for roles in (frozenset(), frozenset({"owner"})):
        with pytest.raises(NotAReviewer):
            await review(
                seeded, "BR-R-0001", "under_review", actor=rv.Actor("x@example.com", roles)
            )
    assert await review_count(seeded) == 0 and await status_of(seeded, "BR-R-0001") == "Candidate"


@sync
@pytest.mark.rule("BR-HR-01")
async def test_the_database_rejects_a_skipped_step_and_a_second_decision(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    with pytest.raises(InvalidTransition):
        await review(seeded, "BR-R-0001", "verified")  # Candidate cannot jump to Verified
    await review(seeded, "BR-R-0001", "under_review")
    await review(seeded, "BR-R-0001", "needs_evidence")
    with pytest.raises(InvalidTransition):
        await review(seeded, "BR-R-0001", "verified")
    assert await review_count(seeded) == 2


@sync
@pytest.mark.rule("BR-HR-01")
async def test_a_decided_finding_can_be_reopened_and_the_history_stays(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    await review(seeded, "BR-R-0001", "under_review")
    await review(seeded, "BR-R-0001", "rejected", reason="Looked wrong.")
    assert await status_of(seeded, "BR-R-0001") == "Rejected"
    await review(seeded, "BR-R-0001", "under_review")  # a mistaken rejection is reopened
    assert await status_of(seeded, "BR-R-0001") == "Under Review"
    await review(seeded, "BR-R-0001", "verified")
    assert await status_of(seeded, "BR-R-0001") == "Verified"
    async with seeded.engine.begin() as conn:
        history = await rv.list_reviews(conn, seeded.snapshot_id, "BR-R-0001")
    assert [r["decision"] for r in history] == [
        "under_review",
        "rejected",
        "under_review",
        "verified",
    ]
    assert history[1]["reason"] == "Looked wrong."  # the earlier decision is still on record


@sync
@pytest.mark.rule("BR-HR-03")
async def test_a_rejection_needs_a_reason_and_keeps_it(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    await review(seeded, "BR-R-0001", "under_review")
    for reason in (None, "", "   "):
        with pytest.raises(InvalidReview, match="reason"):
            await review(seeded, "BR-R-0001", "rejected", reason=reason)
    assert await review_count(seeded) == 1
    done = await review(seeded, "BR-R-0001", "rejected", reason="Condition is wrong.")
    assert (
        done.reason == "Condition is wrong." and await status_of(seeded, "BR-R-0001") == "Rejected"
    )


@sync
async def test_unknown_decisions_and_findings_are_refused(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    with pytest.raises(InvalidReview, match="decision"):
        await review(seeded, "BR-R-0001", "candidate")
    with pytest.raises(FindingNotFound):
        await review(seeded, "BR-R-0404", "under_review")
    assert await review_count(seeded) == 0


@sync
@pytest.mark.rule("BR-HR-04")
async def test_a_correction_is_an_overlay_and_the_original_is_never_overwritten(
    seeded: Seeded,  # noqa: F811
) -> None:
    await make(seeded, finding())
    await review(seeded, "BR-R-0001", "under_review")
    fixed = {"claim": "Shipped orders cannot be cancelled by anyone."}
    await review(seeded, "BR-R-0001", "verified", correction=fixed)
    ctx = fs.FindingsContext(seeded.engine, seeded.ctx.store_root)
    original = await fs.get_finding(ctx, seeded.snapshot_id, seeded.agent_run_id, "BR-R-0001")
    assert original["claim"] == "A shipped order cannot be cancelled."
    async with seeded.engine.begin() as conn:
        reviews = await rv.list_reviews(conn, seeded.snapshot_id, "BR-R-0001")
    view = rv.effective_view(original, reviews)
    assert view["claim"] == fixed["claim"] and view["evidence"] == original["evidence"]
    # A later agent run that matches the finding does not touch the overlay either.
    again = await make(seeded, finding(claim="Another wording."), await add_run(seeded))
    assert (again["id"], again["status"]) == ("BR-R-0001", "Verified")


@sync
async def test_an_invalid_correction_is_refused_and_nothing_is_written(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    await review(seeded, "BR-R-0001", "under_review")
    bad = {"payload": {"condition": "only"}}
    with pytest.raises(InvalidReview, match="V9"):
        await review(seeded, "BR-R-0001", "verified", correction=bad)
    with pytest.raises(InvalidReview):
        await review(seeded, "BR-R-0001", "verified", correction={"confidence": "Guessing"})
    assert (
        await review_count(seeded) == 1 and await status_of(seeded, "BR-R-0001") == "Under Review"
    )


def relationship_payload(
    declared: bool, frm: str = "order_line", cols: str = "order_id"
) -> dict[str, Any]:
    return {
        "object": "relationship",
        "from_table": frm,
        "from_columns": [cols],
        "to_table": "orders",
        "to_columns": ["id"],
        "declared": declared,
        "basis": "foreign key",
    }


@sync
async def test_a_corrected_declaration_is_checked_against_the_ddl(seeded: Seeded) -> None:  # noqa: F811
    run = await add_run(seeded, "database_discovery")
    inferred = finding(
        agent="database_discovery",
        claim="order_line references orders.",
        confidence="Guessing",
        gap="Naming only.",
        evidence=[ref(SQL, 10, 14, file="db/schema.sql")],
        payload=relationship_payload(False),
    )
    made = await make(seeded, inferred, run)
    await review(seeded, made["id"], "under_review")
    access = SnapshotAccess(
        lambda path: SQL if path == "db/schema.sql" else None,
        lambda: extract_schema([("db/schema.sql", SQL)]),
    )
    with pytest.raises(CheckUnavailable):  # no snapshot supplied: fail closed
        await review(
            seeded, made["id"], "verified", correction={"payload": relationship_payload(True)}
        )
    with pytest.raises(InvalidReview, match="V11"):
        await review(
            seeded,
            made["id"],
            "verified",
            correction={"payload": relationship_payload(True, "customer", "customer_id")},
            snapshot=access,
        )
    done = await review(
        seeded,
        made["id"],
        "verified",
        correction={"payload": relationship_payload(True)},
        snapshot=access,
    )
    assert done.correction == {"payload": relationship_payload(True)}
    assert await review_count(seeded) == 2


@sync
async def test_two_reviewers_at_once_cannot_both_take_the_same_step(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    results = await asyncio.gather(
        review(seeded, "BR-R-0001", "under_review"),
        review(seeded, "BR-R-0001", "under_review"),
        return_exceptions=True,
    )
    assert sorted(type(r).__name__ for r in results) == ["InvalidTransition", "Review"]
    assert await review_count(seeded) == 1


@sync
@pytest.mark.rule("BR-HR-04")
async def test_the_database_itself_refuses_to_edit_or_delete_a_review(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    await review(seeded, "BR-R-0001", "under_review")
    async with seeded.engine.begin() as conn:
        with pytest.raises(DBAPIError, match="append-only"):
            await conn.execute(t.review.update().values(decision="verified"))
    async with seeded.engine.begin() as conn:
        with pytest.raises(DBAPIError, match="immutable"):
            await conn.execute(t.finding.update().values(claim="edited"))
