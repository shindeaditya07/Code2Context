"""Contract test: the code-index server over stdio with the official MCP client
(docs/mcp-tool-contracts.md section 6)."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tests.aio import sync

from .mcp_fixture import PLANTED, Seeded, seeded  # noqa: F401  (fixture)

SERVER = Path(__file__).parent / "serve_code_index.py"
TOOLS = {"list_files", "search_code", "get_file", "get_symbol", "grep_code"}


def params(s: Seeded) -> StdioServerParameters:
    env = {
        **{k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT"}},
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "SNAPSHOT_STORE_PATH": str(s.ctx.store_root),
        "PYTHONPATH": str(Path(__file__).parents[2]),
    }
    return StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)


async def call(session: ClientSession, name: str, args: dict[str, Any]) -> Any:
    return await session.call_tool(name, args)


@sync
async def test_exposes_exactly_the_five_contract_tools_with_hidden_args_required(
    seeded: Seeded,  # noqa: F811
) -> None:
    async with stdio_client(params(seeded)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        required = set(tool.inputSchema.get("required", []))
        assert {"snapshot_id", "agent_run_id"} <= required, tool.name
        assert tool.description


@sync
async def test_calls_return_results_and_coded_errors_over_stdio(seeded: Seeded) -> None:  # noqa: F811
    s = seeded
    base = {"snapshot_id": s.snapshot_id, "agent_run_id": s.agent_run_id}
    async with stdio_client(params(s)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await call(session, "list_files", base)
            assert not listed.isError
            body = json.loads(listed.content[0].text)
            assert body["snapshot_id"] == s.snapshot_id and body["files"]

            got = await call(
                session,
                "get_file",
                {
                    **base,
                    "path": "src/main/java/demo/OrderService.java",
                    "start_line": 1,
                    "end_line": 18,
                },
            )
            text = got.content[0].text
            assert not got.isError and PLANTED not in text and "[MASKED:" in text

            found = await call(session, "search_code", {**base, "query": "cancel order"})
            assert not found.isError and PLANTED not in found.content[0].text

            bad = await call(session, "get_file", {**base, "path": "nope.java"})
            assert bad.isError
            assert bad.content[0].text.startswith("E_NOT_FOUND")

            too_big = await call(session, "get_file", {**base, "path": "config/big.properties"})
            assert too_big.isError and "E_LIMIT" in too_big.content[0].text

            wrong_args = await call(session, "get_symbol", {**base})
            assert wrong_args.isError  # missing required `name`: refused by the schema


@pytest.mark.rule("BR-P-05")
def test_no_tool_in_the_server_writes_to_the_snapshot_or_changes_status() -> None:
    # The server exposes five read tools; nothing named like a write or a review exists.
    import services.mcp.code_index as module

    names = {n for n in dir(module) if n.endswith("_tool")}
    assert not any(w in n for n in names for w in ("write", "delete", "review", "status"))
