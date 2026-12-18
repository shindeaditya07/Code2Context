"""code-index tools against a seeded snapshot (build-plan 2.4, mcp-tool-contracts section 2)."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import select

from services.api.db import schema as t
from services.api.findings import evidence
from services.mcp import code_index as ci
from tests.aio import sync

from .mcp_fixture import JAVA, PLANTED, Seeded, seeded  # noqa: F401  (fixture)

JAVA_PATH = "src/main/java/demo/OrderService.java"


async def log_rows(s: Seeded, tool: str) -> list[Any]:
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


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        if p.is_file():
            h.update(p.read_bytes())
            h.update(str(p.stat().st_mtime_ns).encode())
    return h.hexdigest()


# --- list_files -------------------------------------------------------------------------------


@sync
async def test_list_files_hides_excluded_unless_asked(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id)
    paths = [f["path"] for f in out["files"]]
    assert JAVA_PATH in paths and "lib/util.jar" not in paths
    assert out["snapshot_id"] == s.snapshot_id and out["truncated"] is False
    with_excluded = await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id, include_excluded=True)
    jar = next(f for f in with_excluded["files"] if f["path"] == "lib/util.jar")
    assert jar["excluded_reason"] == "binary"  # BR-IN-03


@sync
async def test_list_files_filters_limit_and_truncation(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    java = await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id, language="java")
    assert [f["path"] for f in java["files"]] == [JAVA_PATH]
    prefixed = await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id, path_prefix="db/")
    assert [f["path"] for f in prefixed["files"]] == ["db/schema.sql"]
    one = await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id, limit=1)
    assert len(one["files"]) == 1 and one["truncated"] is True
    for bad in (0, 201):
        with pytest.raises(ToolError, match="E_LIMIT"):
            await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id, limit=bad)


# --- get_file ---------------------------------------------------------------------------------


@sync
async def test_get_file_returns_range_and_its_evidence_hash(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, JAVA_PATH, 8, 12)
    lines = evidence.split_lines(JAVA)
    assert out["text"] == "\n".join(lines[7:12])
    assert out["content_hash"] == evidence.hash_range(JAVA, 8, 12)
    assert out["total_lines"] == len(lines) and out["start_line"] == 8 and out["end_line"] == 12
    rows = await log_rows(s, "get_file")
    assert rows[-1].ranges == [{"file": JAVA_PATH, "start_line": 8, "end_line": 12}]
    assert rows[-1].error_code is None


@sync
async def test_get_file_errors_are_coded_and_logged(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    cases: list[tuple[dict[str, Any], str]] = [
        (dict(path="config/big.properties"), "E_LIMIT"),  # 450 lines, no range
        (dict(path="config/big.properties", start_line=1, end_line=401), "E_LIMIT"),
        (dict(path=JAVA_PATH, start_line=0, end_line=3), "E_INVALID_RANGE"),
        (dict(path=JAVA_PATH, start_line=5, end_line=2), "E_INVALID_RANGE"),
        (dict(path=JAVA_PATH, start_line=1, end_line=9999), "E_INVALID_RANGE"),
        (dict(path="nope/Missing.java"), "E_NOT_FOUND"),
        (dict(path="lib/util.jar"), "E_NOT_FOUND"),  # excluded at ingest
        (dict(path="../../etc/passwd"), "E_NOT_FOUND"),  # not a snapshot file
    ]
    for kwargs, code in cases:
        with pytest.raises(ToolError, match=code):
            await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, **kwargs)
    codes = [r.error_code for r in await log_rows(s, "get_file")]
    assert codes.count("E_LIMIT") == 2 and "E_INVALID_RANGE" in codes and "E_NOT_FOUND" in codes
    ok = await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, "config/big.properties", 1, 400)
    assert ok["end_line"] == 400  # the maximum is allowed


@sync
async def test_unknown_snapshot_or_run_is_not_found(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await ci.list_files(s.ctx, "snap_00000000000000aa", s.agent_run_id)
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await ci.list_files(s.ctx, s.snapshot_id, "00000000-0000-0000-0000-0000000000aa")
    with pytest.raises(ToolError, match="E_NOT_FOUND"):
        await ci.list_files(s.ctx, s.snapshot_id, "not-a-uuid")


# --- masking (BR-SEC-01) ----------------------------------------------------------------------


@pytest.mark.rule("BR-SEC-01")
@sync
async def test_a_planted_secret_never_appears_in_any_tool_result(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    results = [
        await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, JAVA_PATH),
        await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "legacy key limit"),
        await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "legacy key"),
        await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "OrderService"),
        await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id),
    ]
    for r in results:
        assert PLANTED not in json.dumps(r)
    assert "[MASKED:" in results[0]["text"]
    # masking replaces the text but the hash is still of the real range, so evidence verifies
    assert results[0]["content_hash"] == evidence.hash_range(
        JAVA, 1, len(evidence.split_lines(JAVA))
    )
    assert results[0]["content_hash"].startswith("sha256:")  # ids and hashes are not masked


@pytest.mark.rule("BR-SEC-01")
@sync
async def test_paths_and_symbols_of_a_normal_project_survive_masking(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "cancel")
    assert out["matches"][0]["path"] == JAVA_PATH
    assert out["matches"][0]["symbol"] == "OrderService.cancel"


# --- search_code ------------------------------------------------------------------------------


@sync
async def test_search_code_returns_ranges_hashes_and_logs_coverage(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "cancel order shipped", k=3)
    assert 1 <= len(out["results"]) <= 3
    top = out["results"][0]
    assert {"chunk_id", "path", "symbol", "start_line", "end_line", "score", "text"} <= set(top)
    assert top["content_hash"].startswith("sha256:")
    rows = await log_rows(s, "search_code")
    assert len(rows[-1].ranges) == len(out["results"])
    only_sql = await ci.search_code(
        s.ctx, s.snapshot_id, s.agent_run_id, "orders table", language="sql"
    )
    assert {r["path"] for r in only_sql["results"]} == {"db/schema.sql"}


@sync
async def test_search_code_bounds(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    for k in (0, 21):
        with pytest.raises(ToolError, match="E_LIMIT"):
            await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "x", k=k)
    with pytest.raises(ToolError, match="E_INVALID_RANGE"):
        await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "   ")


# --- get_symbol -------------------------------------------------------------------------------


@sync
async def test_get_symbol_matches_bare_and_qualified_names(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    bare = await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "cancel")
    (m,) = bare["matches"]
    assert m["kind"] == "method" and m["signature"] == "public void cancel(Order order) {"
    assert m["start_line"] <= 8 <= m["end_line"]
    qualified = await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "OrderService.cancel")
    assert qualified["matches"] == bare["matches"]
    klass = await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "OrderService", kind="class")
    assert [x["kind"] for x in klass["matches"]] == ["class"]
    none = await ci.get_symbol(s.ctx, s.snapshot_id, s.agent_run_id, "cancel", kind="class")
    assert none["matches"] == []
    rows = await log_rows(s, "get_symbol")
    assert rows[0].ranges  # the signature line was returned, so it counts as coverage


# --- grep_code --------------------------------------------------------------------------------


@sync
async def test_grep_code_regex_prefix_limit_and_truncation(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, r"throw new \w+")
    assert [(m["path"], m["line"]) for m in out["matches"]] == [(JAVA_PATH, 11)]
    assert out["mode"] == "regex" and out["truncated"] is False
    rows = await log_rows(s, "grep_code")
    assert rows[-1].ranges == [{"file": JAVA_PATH, "start_line": 11, "end_line": 11}]
    many = await ci.grep_code(
        s.ctx, s.snapshot_id, s.agent_run_id, r"^line\d+=", path_prefix="config/", limit=5
    )
    assert len(many["matches"]) == 5 and many["truncated"] is True
    nothing = await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "zzz-not-there")
    assert nothing["matches"] == [] and nothing["truncated"] is False


@sync
async def test_grep_code_never_searches_excluded_files(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "binary")
    assert out["matches"] == []


@sync
async def test_grep_code_invalid_regex_is_matched_as_text(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    out = await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "CREATE TABLE orders (")
    assert out["mode"] == "literal"
    assert [m["path"] for m in out["matches"]] == ["db/schema.sql"]


@sync
async def test_grep_code_bounds_and_slow_pattern(
    seeded: Seeded,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = seeded
    with pytest.raises(ToolError, match="E_LIMIT"):
        await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "a" * 201)
    with pytest.raises(ToolError, match="E_INVALID_RANGE"):
        await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "")
    with pytest.raises(ToolError, match="E_LIMIT"):
        await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "x", limit=0)

    def slow(*args: Any, **kwargs: Any) -> list[tuple[int, str]]:
        raise TimeoutError

    monkeypatch.setattr(ci, "_grep_file", slow)
    with pytest.raises(ToolError, match="E_LIMIT"):
        await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "x")


# --- failure handling -------------------------------------------------------------------------


@sync
async def test_unexpected_error_is_a_fixed_message_and_is_logged(
    seeded: Seeded,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = seeded

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"/secret/path {PLANTED}")

    monkeypatch.setattr(ci, "hybrid_search", boom)
    with pytest.raises(ToolError) as caught:
        await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "anything")
    assert str(caught.value).startswith("E_UNAVAILABLE")
    assert PLANTED not in str(caught.value) and "/secret/path" not in str(caught.value)
    assert [r.error_code for r in await log_rows(s, "search_code")] == ["E_UNAVAILABLE"]


@sync
async def test_oversize_result_is_refused_not_truncated(
    seeded: Seeded,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.mcp import common

    s = seeded
    monkeypatch.setattr(common, "MAX_RESULT_CHARS", 100)
    with pytest.raises(ToolError, match="E_LIMIT"):
        await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, JAVA_PATH)


@sync
async def test_tools_never_modify_the_snapshot(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    before = tree_digest(s.root)
    await ci.list_files(s.ctx, s.snapshot_id, s.agent_run_id)
    await ci.get_file(s.ctx, s.snapshot_id, s.agent_run_id, JAVA_PATH)
    await ci.grep_code(s.ctx, s.snapshot_id, s.agent_run_id, "class")
    await ci.search_code(s.ctx, s.snapshot_id, s.agent_run_id, "cancel")
    assert tree_digest(s.root) == before  # BR-P-05
