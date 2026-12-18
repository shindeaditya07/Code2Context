"""Contract test: the schema server over stdio with the official MCP client
(docs/mcp-tool-contracts.md section 6)."""

import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent

from tests.aio import sync

from .mcp_fixture import Seeded, seeded  # noqa: F401  (fixture)

SERVER = Path(__file__).parent / "serve_schema.py"
TOOLS = {"list_tables", "get_table", "list_relationships", "list_objects"}


def text_of(result: CallToolResult) -> str:
    first = result.content[0]
    assert isinstance(first, TextContent)
    return first.text


def params(s: Seeded) -> StdioServerParameters:
    env = {
        **{k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT"}},
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "SNAPSHOT_STORE_PATH": str(s.ctx.store_root),
        "PYTHONPATH": str(Path(__file__).parents[2]),
    }
    return StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)


@sync
async def test_exposes_exactly_the_four_contract_tools_with_hidden_args_required(
    seeded: Seeded,  # noqa: F811
) -> None:
    async with stdio_client(params(seeded)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        assert {"snapshot_id", "agent_run_id"} <= set(tool.inputSchema.get("required", []))
        assert tool.description


@sync
async def test_calls_return_results_and_coded_errors_over_stdio(seeded: Seeded) -> None:  # noqa: F811
    base = {"snapshot_id": seeded.snapshot_id, "agent_run_id": seeded.agent_run_id}
    async with stdio_client(params(seeded)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tables = await session.call_tool("list_tables", base)
            assert not tables.isError
            assert [x["name"] for x in json.loads(text_of(tables))["tables"]][0] == "orders"

            rels = await session.call_tool("list_relationships", base)
            body = json.loads(text_of(rels))
            assert {r["declared"] for r in body["relationships"]} == {True, False}
            assert rels.structuredContent == body

            missing = await session.call_tool("get_table", {**base, "name": "nope"})
            assert missing.isError and text_of(missing).startswith("E_NOT_FOUND")

            bad_kind = await session.call_tool("list_objects", {**base, "kind": "table"})
            assert bad_kind.isError and text_of(bad_kind).startswith("E_INVALID_RANGE")
