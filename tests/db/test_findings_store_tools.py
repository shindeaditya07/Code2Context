"""findings-store tools against a seeded snapshot (build-plan 3.3, mcp-tool-contracts section 4)."""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import func, insert, select

from services.api.db import schema as t
from services.api.findings.evidence import hash_range
from services.mcp import findings_store as fs
from services.mcp.findings_store import FindingsContext
from tests.aio import sync

from .mcp_fixture import JAVA, PLANTED, SQL, Seeded, seeded  # noqa: F401  (fixture)
from .test_schema_tools import tree_file

NOW = datetime(2026, 12, 23, tzinfo=UTC)
RULE = {
    "condition": "order is shipped",
    "action": "reject",
    "outcome": "exception",
    "rule_kind": "validation",
}


def ref(
    text: str, start: int, end: int, file: str = "src/main/java/demo/OrderService.java"
) -> dict[str, Any]:
    return {
        "file": file,
        "start_line": start,
        "end_line": end,
        "content_hash": hash_range(text, start, end),
    }


def java(start: int, end: int) -> dict[str, Any]:
    return ref(JAVA, start, end)


def finding(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agent": "business_rules",
        "agent_version": "0.0.1",
        "kind": "code_fact",
        "claim": "A shipped order cannot be cancelled.",
        "confidence": "Certain",
        "gap": None,
        "missing_input": None,
        "evidence": [java(9, 13)],
        "flags": [],
        "payload": RULE,
    }
    return {**base, **fields}


def ctx_of(s: Seeded) -> FindingsContext:
    return FindingsContext(s.engine, s.ctx.store_root, now=lambda: NOW)


async def make(s: Seeded, raw: dict[str, Any], run: str | None = None) -> dict[str, Any]:
    return await fs.create_finding(ctx_of(s), s.snapshot_id, run or s.agent_run_id, raw)


async def count(s: Seeded, table: Any) -> int:
    async with s.engine.begin() as conn:
        return int(
            (
                await conn.execute(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.snapshot_id == s.snapshot_id)
                )
            ).scalar_one()
        )


async def add_run(s: Seeded, agent: str = "business_rules", status: str = "running") -> str:
    async with s.engine.begin() as conn:
        base = (
            await conn.execute(
                select(t.agent_run.c.run_id, t.agent_run.c.project_id).where(
                    t.agent_run.c.agent_run_id == uuid.UUID(s.agent_run_id)
                )
            )
        ).one()
        new = uuid.uuid4()
        await conn.execute(
            insert(t.agent_run).values(
                agent_run_id=new,
                run_id=base.run_id,
                project_id=base.project_id,
                agent=agent,
                agent_version="0.0.1",
                prompt_hash="sha256:" + "0" * 64,
                model="fake",
                status=status,
                cost_inr=0,
            )
        )
    return str(new)


async def rejection(s: Seeded, raw: dict[str, Any], code: str, run: str | None = None) -> str:
    with pytest.raises(ToolError) as raised:
        await make(s, raw, run)
    assert str(raised.value).startswith(code + ":"), str(raised.value)
    return str(raised.value)


@sync
async def test_a_valid_finding_is_stored_as_candidate_with_a_minted_id(seeded: Seeded) -> None:  # noqa: F811
    out = await make(seeded, finding())
    assert out == {
        "snapshot_id": seeded.snapshot_id,
        "id": "BR-R-0001",
        "status": "Candidate",
        "matched_existing": False,
    }
    assert await count(seeded, t.finding) == 1 and await count(seeded, t.evidence) == 1
    got = await fs.get_finding(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "BR-R-0001")
    assert got["evidence"] == [java(9, 13)]
    assert got["status"] == "Candidate" and got["agent_version"] == "0.0.1"
    assert got["payload"] == RULE and got["flags"] == []


@sync
async def test_the_same_finding_again_matches_and_writes_no_second_row(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding())
    # A retried run: a new agent run, the same evidence, different wording.
    retry = await add_run(seeded)
    again = await make(seeded, finding(claim="Cancelling a shipped order fails."), retry)
    assert (again["id"], again["matched_existing"], again["status"]) == (
        "BR-R-0001",
        True,
        "Candidate",
    )
    assert await count(seeded, t.finding) == 1


@sync
async def test_two_findings_on_the_same_lines_in_one_run_stay_two_findings(seeded: Seeded) -> None:  # noqa: F811
    first = await make(seeded, finding(claim="Free shipping at 500."))
    second = await make(seeded, finding(claim="Free shipping at 1000."))
    assert (first["id"], second["id"]) == ("BR-R-0001", "BR-R-0002")
    assert second["matched_existing"] is False


@sync
async def test_a_retry_matches_each_stored_finding_once(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding(claim="Free shipping at 500."))
    await make(seeded, finding(claim="Free shipping at 1000."))
    retry = await add_run(seeded)
    a = await make(seeded, finding(claim="Free shipping at 1000."), retry)
    b = await make(seeded, finding(claim="Free shipping at 500."), retry)
    assert (a["id"], a["matched_existing"]) == ("BR-R-0002", True)
    assert (b["id"], b["matched_existing"]) == ("BR-R-0001", True)
    c = await make(seeded, finding(claim="A third rule."), retry)
    assert (c["id"], c["matched_existing"]) == ("BR-R-0003", False)
    assert await count(seeded, t.finding) == 3


@sync
async def test_concurrent_creates_never_mint_the_same_id(seeded: Seeded) -> None:  # noqa: F811
    spans = [(6, 6), (9, 13), (15, 17)]
    outs = await asyncio.gather(
        *(
            make(seeded, finding(claim=f"Rule {n}.", evidence=[java(*s)]))
            for n, s in enumerate(spans)
        )
    )
    assert sorted(o["id"] for o in outs) == ["BR-R-0001", "BR-R-0002", "BR-R-0003"]


@sync
async def test_a_rejected_finding_leaves_nothing_but_a_log_row(seeded: Seeded) -> None:  # noqa: F811
    message = await rejection(seeded, finding(evidence=[]), "E_RULE_VIOLATION:V1")
    assert "evidence" in message
    assert await count(seeded, t.finding) == 0 and await count(seeded, t.evidence) == 0
    async with seeded.engine.begin() as conn:
        codes = (
            (
                await conn.execute(
                    select(t.tool_call_log.c.error_code).where(
                        t.tool_call_log.c.snapshot_id == seeded.snapshot_id,
                        t.tool_call_log.c.tool == "create_finding",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert codes == ["E_RULE_VIOLATION:V1"]


@sync
async def test_evidence_is_verified_on_every_write(seeded: Seeded) -> None:  # noqa: F811
    wrong = {**java(9, 13), "content_hash": "sha256:" + "0" * 64}
    assert "hash" in await rejection(seeded, finding(evidence=[wrong]), "E_RULE_VIOLATION:V7")
    past_end = ref(JAVA * 3, 40, 41)
    await rejection(seeded, finding(evidence=[past_end]), "E_RULE_VIOLATION:V7")
    binary = ref("x\n", 1, 1, file="lib/util.jar")  # excluded at ingest: not citable
    await rejection(seeded, finding(evidence=[binary]), "E_RULE_VIOLATION:V7")
    await rejection(
        seeded, finding(evidence=[ref("x\n", 1, 1, file="../etc/passwd")]), "E_RULE_VIOLATION:V7"
    )
    assert await count(seeded, t.finding) == 0


@sync
async def test_a_supplied_status_id_or_snapshot_id_is_rejected(seeded: Seeded) -> None:  # noqa: F811
    await rejection(seeded, finding(status="Verified"), "E_RULE_VIOLATION:V8")
    await rejection(seeded, finding(id="BR-R-0099"), "E_INVALID_INPUT")
    await rejection(seeded, finding(snapshot_id=seeded.snapshot_id), "E_INVALID_INPUT")
    assert await count(seeded, t.finding) == 0


@sync
async def test_business_intent_can_never_be_certain(seeded: Seeded) -> None:  # noqa: F811
    await rejection(seeded, finding(kind="business_intent"), "E_RULE_VIOLATION:V5")
    out = await make(
        seeded, finding(kind="business_intent", confidence="Guessing", gap="Intent not visible.")
    )
    assert out["status"] == "Candidate"


@sync
async def test_unknown_needs_no_evidence_and_is_stored(seeded: Seeded) -> None:  # noqa: F811
    out = await make(
        seeded, finding(confidence="Unknown", evidence=[], missing_input="The caller's source.")
    )
    assert out["id"] == "BR-R-0001"
    got = await fs.get_finding(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "BR-R-0001")
    assert got["evidence"] == [] and got["missing_input"] == "The caller's source."


def relationship(
    declared: bool = True, frm: str = "order_line", cols: str = "order_id"
) -> dict[str, Any]:
    return finding(
        agent="database_discovery",
        claim="order_line references orders.",
        evidence=[ref(SQL, 10, 14, file="db/schema.sql")],
        payload={
            "object": "relationship",
            "from_table": frm,
            "from_columns": [cols],
            "to_table": "orders",
            "to_columns": ["id"],
            "declared": declared,
            "basis": "foreign key",
        },
    )


@sync
async def test_declared_relationships_are_checked_against_the_ddl(seeded: Seeded) -> None:  # noqa: F811
    run = await add_run(seeded, "database_discovery")
    ok = await make(seeded, relationship(), run)
    assert ok["id"] == "DB-T-0001"
    message = await rejection(
        seeded, relationship(frm="customer", cols="customer_id"), "E_RULE_VIOLATION:V11", run
    )
    assert "matches no foreign key" in message
    inferred = await make(
        seeded,
        {
            **relationship(False, "customer", "customer_id"),
            "confidence": "Guessing",
            "gap": "Naming only.",
        },
        run,
    )
    assert inferred["matched_existing"] is False


@sync
async def test_an_unreadable_cited_file_or_schema_fails_closed(seeded: Seeded) -> None:  # noqa: F811
    run = await add_run(seeded, "database_discovery")
    target = tree_file(seeded, "db/schema.sql")
    target.parent.chmod(0o755)  # snapshots are read-only on disk; this test breaks one on purpose
    target.unlink()
    await rejection(seeded, relationship(), "E_CHECK_UNAVAILABLE", run)
    await rejection(
        seeded, finding(evidence=[ref(SQL, 10, 14, file="db/schema.sql")]), "E_CHECK_UNAVAILABLE"
    )
    assert await count(seeded, t.finding) == 0


@sync
async def test_the_finding_must_come_from_the_running_agent_it_names(seeded: Seeded) -> None:  # noqa: F811
    assert "agent" in await rejection(seeded, finding(agent_version="9.9.9"), "E_INVALID_INPUT")
    other = relationship()
    assert "agent" in await rejection(seeded, other, "E_INVALID_INPUT")  # a business_rules run
    done = await add_run(seeded, status="completed")
    assert "running" in await rejection(seeded, finding(), "E_INVALID_INPUT", done)
    assert await count(seeded, t.finding) == 0


@sync
async def test_too_many_evidence_references_is_a_limit_error(seeded: Seeded) -> None:  # noqa: F811
    refs = [java(9, 13)] * (fs.MAX_EVIDENCE_REFS + 1)
    await rejection(seeded, finding(evidence=refs), "E_LIMIT")


@sync
async def test_unknown_snapshot_and_run_are_not_found(seeded: Seeded) -> None:  # noqa: F811
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await fs.create_finding(ctx_of(seeded), "snap_" + "0" * 16, seeded.agent_run_id, finding())
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await make(seeded, finding(), "00000000-0000-0000-0000-000000000000")


@sync
async def test_results_are_masked_before_they_are_returned(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding(claim=f"The legacy key is {PLANTED}."))
    got = await fs.get_finding(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "BR-R-0001")
    assert PLANTED not in got["claim"]
    listed = await fs.list_findings(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id)
    assert PLANTED not in listed["findings"][0]["claim"]


async def review(s: Seeded, finding_id: str, decision: str, at: int) -> None:
    async with s.engine.begin() as conn:
        await conn.execute(
            insert(t.review).values(
                review_id=uuid.uuid4(),
                finding_id=finding_id,
                snapshot_id=s.snapshot_id,
                project_id=s.project_id,
                reviewer="reviewer",
                decision=decision,
                reason="because" if decision == "rejected" else None,
                created_at=datetime(2026, 12, 23, 10, at, tzinfo=UTC),
            )
        )


@sync
async def test_list_findings_filters_and_truncates(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding(claim="One.", evidence=[java(6, 6)]))
    await make(
        seeded,
        finding(
            claim="Two.",
            kind="inference",
            confidence="Likely",
            evidence=[java(9, 13), java(15, 17)],
        ),
    )
    await make(
        seeded, finding(claim="Three.", confidence="Unknown", evidence=[], missing_input="m")
    )
    c, s, r = ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id
    everything = await fs.list_findings(c, s, r)
    assert [f["id"] for f in everything["findings"]] == ["BR-R-0001", "BR-R-0002", "BR-R-0003"]
    assert everything["findings"][1] == {
        "id": "BR-R-0002",
        "agent": "business_rules",
        "kind": "inference",
        "claim": "Two.",
        "confidence": "Likely",
        "status": "Candidate",
        "evidence_count": 2,
    }
    assert [f["id"] for f in (await fs.list_findings(c, s, r, kind="inference"))["findings"]] == [
        "BR-R-0002"
    ]
    assert [
        f["id"] for f in (await fs.list_findings(c, s, r, min_confidence="Likely"))["findings"]
    ] == [
        "BR-R-0001",
        "BR-R-0002",
    ]
    assert (await fs.list_findings(c, s, r, agent="integration"))["findings"] == []
    page = await fs.list_findings(c, s, r, limit=2)
    assert len(page["findings"]) == 2 and page["truncated"] is True
    assert everything["truncated"] is False


@sync
async def test_status_comes_from_the_latest_review_not_from_the_finding(seeded: Seeded) -> None:  # noqa: F811
    await make(seeded, finding(claim="One.", evidence=[java(6, 6)]))
    await make(seeded, finding(claim="Two."))
    await review(seeded, "BR-R-0001", "under_review", 1)
    await review(seeded, "BR-R-0001", "verified", 2)
    await review(seeded, "BR-R-0002", "rejected", 1)
    c, s, r = ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id
    assert (await fs.get_finding(c, s, r, "BR-R-0001"))["status"] == "Verified"
    verified = await fs.list_findings(c, s, r, status="Verified")
    assert [f["id"] for f in verified["findings"]] == ["BR-R-0001"]
    assert [f["id"] for f in (await fs.list_findings(c, s, r, status="Rejected"))["findings"]] == [
        "BR-R-0002"
    ]
    assert (await fs.list_findings(c, s, r, status="Candidate"))["findings"] == []
    # Matching an existing finding reports its reviewed status and writes nothing.
    retry = await add_run(seeded)
    again = await make(seeded, finding(claim="One again.", evidence=[java(6, 6)]), retry)
    assert (again["id"], again["status"], again["matched_existing"]) == (
        "BR-R-0001",
        "Verified",
        True,
    )


@sync
async def test_filter_values_and_limits_are_validated(seeded: Seeded) -> None:  # noqa: F811
    c, s, r = ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id
    bad_filters: list[dict[str, Any]] = [
        {"agent": "x"},
        {"kind": "x"},
        {"status": "x"},
        {"min_confidence": "x"},
    ]
    for bad in bad_filters:
        with pytest.raises(ToolError, match="E_INVALID_INPUT"):
            await fs.list_findings(c, s, r, **bad)
    with pytest.raises(ToolError, match="E_LIMIT"):
        await fs.list_findings(c, s, r, limit=201)


@sync
async def test_get_finding_unknown_id_is_not_found(seeded: Seeded) -> None:  # noqa: F811
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await fs.get_finding(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "BR-R-0404")


@sync
async def test_a_retried_unknown_finding_with_the_same_claim_matches_and_writes_no_second_row(
    seeded: Seeded,  # noqa: F811
) -> None:
    unknown = finding(
        claim="The caller is not visible.", confidence="Unknown", evidence=[], missing_input="m"
    )
    first = await make(seeded, unknown)
    retry = await add_run(seeded)
    again = await make(seeded, unknown, retry)
    reworded = await make(seeded, {**unknown, "claim": "Who calls this is hidden."}, retry)
    assert (first["id"], again["id"], again["matched_existing"]) == ("BR-R-0001", "BR-R-0001", True)
    assert (reworded["id"], reworded["matched_existing"]) == ("BR-R-0002", False)
    assert await count(seeded, t.finding) == 2
