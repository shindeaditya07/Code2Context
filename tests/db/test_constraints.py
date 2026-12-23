"""Database-level invariants. Each rule is enforced by the database, not only by the application."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t

from .conftest import in_tx

PROJECT = uuid.UUID(int=1)
SNAP = "snap_0123456789abcdef"
H = "sha256:" + "a" * 64
NOW = datetime(2026, 12, 9, tzinfo=UTC)


async def refuses(conn: AsyncConnection, statement: Any) -> None:
    """The statement must fail; a savepoint keeps the outer transaction usable."""
    with pytest.raises(DBAPIError):
        async with conn.begin_nested():
            await conn.execute(statement)


async def make_snapshot(conn: AsyncConnection, snap: str = SNAP, checksum: str = "c1") -> None:
    await conn.execute(
        insert(t.snapshot).values(
            snapshot_id=snap,
            project_id=PROJECT,
            source_kind="git_ref",
            source_ref="abc",
            checksum=checksum,
            created_at=NOW,
            file_count=1,
            line_count=1,
            read_only_path="/x",
        )
    )


def finding_row(fid: str = "BR-R-0001", **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": fid,
        "project_id": PROJECT,
        "agent": "business_rules",
        "agent_version": "0.1.0",
        "snapshot_id": SNAP,
        "kind": "code_fact",
        "claim": "c",
        "confidence": "Certain",
        "status": "Candidate",
        "flags": [],
        "payload": {},
        "created_at": NOW,
    }
    row.update(over)
    return row


def run_tx(body: Callable[[AsyncConnection], Awaitable[None]]) -> None:
    in_tx(body)


def test_snapshot_rules(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        with pytest.raises(DBAPIError):  # unique checksum per project
            async with conn.begin_nested():
                await make_snapshot(conn, snap="snap_fedcba9876543210", checksum="c1")
        with pytest.raises(DBAPIError):  # id format
            async with conn.begin_nested():
                await make_snapshot(conn, snap="not-a-snapshot", checksum="c2")

    run_tx(body)


def test_file_encoding_is_a_closed_set(migrated: None) -> None:
    # OQ-7
    def row(path: str, encoding: str | None) -> dict[str, Any]:
        return {
            "snapshot_id": SNAP,
            "project_id": PROJECT,
            "path": path,
            "line_count": 1,
            "content_hash": H,
            "encoding": encoding,
        }

    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        for i, ok in enumerate(["utf-8", "cp1252", "latin-1", None]):
            await conn.execute(insert(t.file).values(row(f"ok{i}.java", ok)))
        await refuses(conn, insert(t.file).values(row("bad.java", "utf-16")))

    run_tx(body)


@pytest.mark.rule("BR-CF-03")
@pytest.mark.rule("BR-P-02")
def test_finding_confidence_constraints(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await refuses(conn, insert(t.finding).values(finding_row(kind="business_intent")))
        await refuses(conn, insert(t.finding).values(finding_row(confidence="Guessing")))
        await refuses(conn, insert(t.finding).values(finding_row(confidence="Unknown")))
        await conn.execute(
            insert(t.finding).values(
                finding_row(confidence="Unknown", missing_input="the batch config")
            )
        )

    run_tx(body)


@pytest.mark.rule("BR-P-04")
def test_new_finding_must_be_candidate(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await refuses(conn, insert(t.finding).values(finding_row(status="Verified")))

    run_tx(body)


@pytest.mark.rule("BR-HR-04")
def test_finding_claim_is_immutable_but_status_can_move(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await conn.execute(insert(t.finding).values(finding_row()))
        await refuses(conn, update(t.finding).values(claim="edited"))
        await refuses(conn, update(t.finding).values(confidence="Likely"))
        await conn.execute(update(t.finding).values(status="Under Review"))

    run_tx(body)


@pytest.mark.rule("BR-P-04")
def test_verified_requires_a_verifying_review_row(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await conn.execute(insert(t.finding).values(finding_row()))
        await refuses(conn, update(t.finding).values(status="Verified"))
        await conn.execute(
            insert(t.review).values(
                review_id=uuid.uuid4(),
                finding_id="BR-R-0001",
                snapshot_id=SNAP,
                project_id=PROJECT,
                reviewer="owner",
                decision="verified",
                created_at=NOW,
            )
        )
        await conn.execute(update(t.finding).values(status="Verified"))

    run_tx(body)


@pytest.mark.rule("BR-HR-03")
def test_rejection_requires_reason(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await conn.execute(insert(t.finding).values(finding_row()))
        await refuses(
            conn,
            insert(t.review).values(
                review_id=uuid.uuid4(),
                finding_id="BR-R-0001",
                snapshot_id=SNAP,
                project_id=PROJECT,
                reviewer="owner",
                decision="rejected",
                created_at=NOW,
            ),
        )

    run_tx(body)


def test_evidence_and_audit_log_are_append_only(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await conn.execute(insert(t.finding).values(finding_row()))
        await conn.execute(
            insert(t.evidence).values(
                evidence_id=uuid.uuid4(),
                finding_id="BR-R-0001",
                snapshot_id=SNAP,
                project_id=PROJECT,
                ordinal=0,
                file="A.java",
                start_line=1,
                end_line=2,
                content_hash=H,
            )
        )
        await conn.execute(
            insert(t.audit_log).values(
                project_id=PROJECT, at=NOW, actor="owner", action="x", detail={}
            )
        )
        await refuses(conn, update(t.evidence).values(file="B.java"))
        await refuses(conn, delete(t.evidence))
        await refuses(conn, update(t.audit_log).values(actor="someone"))
        await refuses(conn, delete(t.audit_log))
        await refuses(conn, delete(t.finding))

    run_tx(body)


@pytest.mark.rule("BR-SEC-05")
def test_snapshot_deletion_cascades_and_audit_survives(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await conn.execute(insert(t.finding).values(finding_row()))
        await conn.execute(
            insert(t.audit_log).values(
                project_id=PROJECT,
                at=NOW,
                actor="owner",
                action="snapshot.delete",
                snapshot_id=SNAP,
                detail={},
            )
        )
        await conn.execute(delete(t.snapshot).where(t.snapshot.c.snapshot_id == SNAP))
        assert (await conn.execute(select(t.finding.c.id))).all() == []
        # Only this snapshot's rows: audit_log is append-only, so other tests' committed rows stay
        audit = select(t.audit_log.c.audit_id).where(t.audit_log.c.snapshot_id == SNAP)
        assert len((await conn.execute(audit)).all()) == 1

    run_tx(body)


def test_masking_event_has_no_value_column_and_rejects_negative_count() -> None:
    assert {c.name for c in t.masking_event.c} >= {"type", "count"}
    assert "value" not in t.masking_event.c


def test_masking_negative_count_refused(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await refuses(
            conn,
            insert(t.masking_event).values(
                masking_event_id=uuid.uuid4(),
                project_id=PROJECT,
                snapshot_id=SNAP,
                type="aws_key",
                count=-1,
                created_at=NOW,
            ),
        )

    run_tx(body)


OTHER = "snap_fedcba9876543210"


def test_finding_id_is_unique_per_snapshot_not_globally(migrated: None) -> None:
    """OQ-6: the same ID may exist in two snapshots, never twice in one."""

    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap=OTHER, checksum="c2")
        await conn.execute(insert(t.finding).values(finding_row()))
        await conn.execute(insert(t.finding).values(finding_row(snapshot_id=OTHER)))
        await refuses(conn, insert(t.finding).values(finding_row()))

    run_tx(body)


@pytest.mark.rule("BR-P-04")
def test_verifying_review_must_be_for_the_same_snapshot(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap=OTHER, checksum="c2")
        await conn.execute(insert(t.finding).values(finding_row()))
        await conn.execute(insert(t.finding).values(finding_row(snapshot_id=OTHER)))
        await conn.execute(
            insert(t.review).values(
                review_id=uuid.uuid4(),
                finding_id="BR-R-0001",
                snapshot_id=SNAP,
                project_id=PROJECT,
                reviewer="owner",
                decision="verified",
                created_at=NOW,
            )
        )
        # the review verified the finding in SNAP, not the same-numbered one in OTHER
        await refuses(
            conn,
            update(t.finding).where(t.finding.c.snapshot_id == OTHER).values(status="Verified"),
        )
        await conn.execute(
            update(t.finding).where(t.finding.c.snapshot_id == SNAP).values(status="Verified")
        )

    run_tx(body)


def test_review_needs_an_existing_finding_in_its_snapshot(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap=OTHER, checksum="c2")
        await conn.execute(insert(t.finding).values(finding_row()))
        await refuses(
            conn,
            insert(t.review).values(
                review_id=uuid.uuid4(),
                finding_id="BR-R-0001",
                snapshot_id=OTHER,
                project_id=PROJECT,
                reviewer="owner",
                decision="under_review",
                created_at=NOW,
            ),
        )

    run_tx(body)
