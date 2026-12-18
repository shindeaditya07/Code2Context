"""schema tools against a seeded snapshot (build-plan 2.5, mcp-tool-contracts section 3)."""

import json
import os
from pathlib import Path
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import select

from services.api.db import schema as t
from services.api.findings import evidence
from services.api.ingest.store import snapshot_dir
from services.mcp import schema as st
from services.mcp.schema import SchemaContext
from tests.aio import sync

from .mcp_fixture import SQL, Seeded, seeded  # noqa: F401  (fixture)


def tree_file(s: Seeded, rel: str) -> Path:
    return snapshot_dir(s.ctx.store_root, s.snapshot_id) / "tree" / rel


def ctx_of(s: Seeded) -> SchemaContext:
    return SchemaContext(s.engine, s.ctx.store_root)


async def logged(s: Seeded, tool: str) -> list[Any]:
    async with s.engine.begin() as conn:
        return list(
            (
                await conn.execute(
                    select(t.tool_call_log.c.ranges, t.tool_call_log.c.error_code).where(
                        t.tool_call_log.c.snapshot_id == s.snapshot_id,
                        t.tool_call_log.c.tool == tool,
                    )
                )
            ).all()
        )


@sync
async def test_list_tables_with_locations_and_limit(seeded: Seeded) -> None:  # noqa: F811
    out = await st.list_tables(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id)
    assert [x["name"] for x in out["tables"]] == ["orders", "customer", "order_line"]
    assert out["tables"][0] == {
        "name": "orders",
        "column_count": 3,
        "source_file": "db/schema.sql",
        "start_line": 1,
    }
    assert out["unreadable_statements"] == [] and out["truncated"] is False
    one = await st.list_tables(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, 1)
    assert len(one["tables"]) == 1 and one["truncated"] is True


@sync
async def test_get_table_has_columns_keys_and_citable_hash(seeded: Seeded) -> None:  # noqa: F811
    out = await st.get_table(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "ORDER_LINE")
    assert out["name"] == "order_line"
    cols = {c["name"]: c for c in out["columns"]}
    assert cols["line_id"]["primary_key"] is True and cols["order_id"]["nullable"] is False
    (fk,) = out["declared_foreign_keys"]
    assert (fk["columns"], fk["ref_table"], fk["ref_columns"]) == (["order_id"], "orders", ["id"])
    text = tree_file(seeded, "db/schema.sql").read_text(encoding="utf-8")
    assert out["content_hash"] == evidence.hash_range(text, out["start_line"], out["end_line"])
    assert out["also_defined_in"] == []


@sync
async def test_relationships_separate_declared_from_implied(seeded: Seeded) -> None:  # noqa: F811
    c = ctx_of(seeded)
    out = await st.list_relationships(c, seeded.snapshot_id, seeded.agent_run_id)
    pairs = {(r["from_table"], r["to_table"], r["declared"]) for r in out["relationships"]}
    assert pairs == {("order_line", "orders", True), ("orders", "customer", False)}
    implied = next(r for r in out["relationships"] if not r["declared"])
    assert implied["basis"] == "column name matches primary key of target table"
    assert implied["source_file"] is None  # nothing in DDL declares it
    only = await st.list_relationships(c, seeded.snapshot_id, seeded.agent_run_id, False)
    assert {r["declared"] for r in only["relationships"]} == {True}


@sync
async def test_list_objects_by_kind_and_coded_error_for_a_bad_kind(seeded: Seeded) -> None:  # noqa: F811
    c = ctx_of(seeded)
    views = await st.list_objects(c, seeded.snapshot_id, seeded.agent_run_id, "view")
    assert [o["name"] for o in views["objects"]] == ["open_orders"]
    idx = await st.list_objects(c, seeded.snapshot_id, seeded.agent_run_id, "index")
    assert [o["name"] for o in idx["objects"]] == ["orders_status_ix"]
    with pytest.raises(ToolError, match="E_INVALID_RANGE"):
        await st.list_objects(c, seeded.snapshot_id, seeded.agent_run_id, "table")
    with pytest.raises(ToolError, match="E_LIMIT"):
        await st.list_objects(c, seeded.snapshot_id, seeded.agent_run_id, "view", 201)


@sync
async def test_unknown_table_snapshot_and_run_are_coded_errors(seeded: Seeded) -> None:  # noqa: F811
    c = ctx_of(seeded)
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await st.get_table(c, seeded.snapshot_id, seeded.agent_run_id, "nope")
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await st.list_tables(c, "0" * 64, seeded.agent_run_id)
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await st.list_tables(c, seeded.snapshot_id, "00000000-0000-0000-0000-000000000000")
    assert [r.error_code for r in await logged(seeded, "get_table")] == ["E_NOT_FOUND"]


@sync
async def test_never_returns_row_data(seeded: Seeded) -> None:  # noqa: F811
    """Business rules 7.7: schema only. The INSERT in the fixture must not surface anywhere."""
    assert "row-data-marker" in SQL
    c = ctx_of(seeded)
    outs = [
        await st.list_tables(c, seeded.snapshot_id, seeded.agent_run_id),
        await st.get_table(c, seeded.snapshot_id, seeded.agent_run_id, "orders"),
        await st.list_relationships(c, seeded.snapshot_id, seeded.agent_run_id),
        await st.list_objects(c, seeded.snapshot_id, seeded.agent_run_id, "view"),
    ]
    assert all("row-data-marker" not in json.dumps(o) for o in outs)


@sync
async def test_calls_log_the_ranges_they_covered(seeded: Seeded) -> None:  # noqa: F811
    await st.get_table(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id, "orders")
    (row,) = await logged(seeded, "get_table")
    assert row.error_code is None
    assert row.ranges[0]["file"] == "db/schema.sql" and row.ranges[0]["start_line"] == 1


@sync
async def test_an_unreadable_sql_file_fails_closed(seeded: Seeded) -> None:  # noqa: F811
    target = tree_file(seeded, "db/schema.sql")
    os.chmod(target.parent, 0o700)  # snapshots are read-only; this test simulates a damaged store
    target.unlink()  # the manifest still lists it
    with pytest.raises(ToolError, match="E_UNAVAILABLE"):
        await st.list_tables(ctx_of(seeded), seeded.snapshot_id, seeded.agent_run_id)
    assert [r.error_code for r in await logged(seeded, "list_tables")] == ["E_UNAVAILABLE"]
