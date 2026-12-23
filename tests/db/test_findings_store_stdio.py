"""Contract test: the findings-store server over stdio with the official MCP client
(docs/mcp-tool-contracts.md sections 4 and 6)."""

import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent

from tests.aio import sync

from .mcp_fixture import JAVA, Seeded, seeded  # noqa: F401  (fixture)
from .test_findings_store_tools import finding, java

SERVER = Path(__file__).parent / "serve_findings_store.py"
TOOLS = {"create_finding", "list_findings", "get_finding"}
ROOT = Path(__file__).parents[2]


def text_of(result: CallToolResult) -> str:
    first = result.content[0]
    assert isinstance(first, TextContent)
    return first.text


def params(s: Seeded) -> StdioServerParameters:
    env = {
        **{k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT"}},
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "SNAPSHOT_STORE_PATH": str(s.ctx.store_root),
        "PYTHONPATH": str(ROOT),
    }
    return StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)


@sync
async def test_exposes_exactly_the_three_contract_tools_and_no_review_or_status_tool(
    seeded: Seeded,  # noqa: F811
) -> None:
    async with stdio_client(params(seeded)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
    assert {t.name for t in tools} == TOOLS  # BR-P-04, BR-HR-02: review is not an MCP tool
    for tool in tools:
        assert {"snapshot_id", "agent_run_id"} <= set(tool.inputSchema.get("required", []))
        assert tool.description


@sync
async def test_create_get_and_coded_errors_over_stdio(seeded: Seeded) -> None:  # noqa: F811
    base: dict[str, Any] = {"snapshot_id": seeded.snapshot_id, "agent_run_id": seeded.agent_run_id}
    async with stdio_client(params(seeded)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            made = await session.call_tool("create_finding", {**base, "finding": finding()})
            assert not made.isError
            assert json.loads(text_of(made))["id"] == "BR-R-0001"
            got = await session.call_tool("get_finding", {**base, "id": "BR-R-0001"})
            assert json.loads(text_of(got))["evidence"] == [java(9, 13)]
            bad = await session.call_tool(
                "create_finding", {**base, "finding": finding(confidence="Certain", evidence=[])}
            )
            assert bad.isError and text_of(bad).startswith("E_RULE_VIOLATION:V1:")
            status = await session.call_tool(
                "create_finding", {**base, "finding": finding(status="Verified")}
            )
            assert status.isError and text_of(status).startswith("E_RULE_VIOLATION:V8:")
