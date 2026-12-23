"""Toolbox tests: hidden arguments, allowlist and failure mapping (mcp-tool-contracts.md s1)."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp import StdioServerParameters
from mcp.types import CallToolResult, TextContent

from services.api.agents.toolbox import (
    UNAVAILABLE,
    McpToolbox,
    ToolboxError,
    open_toolbox,
    strip_hidden,
)
from tests.aio import sync

HIDDEN = {"snapshot_id": "snap-1", "agent_run_id": "run-1"}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "snapshot_id": {"type": "string"},
        "agent_run_id": {"type": "string"},
        "path": {"type": "string"},
    },
    "required": ["snapshot_id", "agent_run_id", "path"],
}


class FakeSession:
    def __init__(self, names: list[str], reply: Any = None, delay: float = 0.0) -> None:
        self.tools = [
            SimpleNamespace(name=n, description=f"{n}!", inputSchema=SCHEMA) for n in names
        ]
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self._reply = reply
        self._delay = delay

    async def list_tools(self) -> Any:
        return SimpleNamespace(tools=self.tools)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        self.sent.append((name, dict(arguments or {})))
        await asyncio.sleep(self._delay)
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply or CallToolResult(
            content=[TextContent(type="text", text="ok")], isError=False
        )


def build(session: FakeSession, allow: list[str], **kw: Any) -> Any:
    return McpToolbox.build({"s": session}, allowlist=allow, hidden_values=HIDDEN, **kw)


def test_strip_hidden_removes_the_two_arguments_and_leaves_the_rest() -> None:
    clean = strip_hidden(SCHEMA)
    assert clean["properties"] == {"path": {"type": "string"}} and clean["required"] == ["path"]
    assert "snapshot_id" in SCHEMA["properties"]  # the original is not touched
    assert "required" not in strip_hidden({"type": "object", "required": ["snapshot_id"]})


@sync
async def test_only_allowlisted_tools_are_offered_and_their_schemas_hide_the_ids() -> None:
    box = await build(
        FakeSession(["get_file", "create_finding", "list_files"]), ["get_file", "list_files"]
    )
    assert [s.name for s in box.specs()] == ["get_file", "list_files"]
    assert all("snapshot_id" not in s.parameters["properties"] for s in box.specs())
    assert box.specs()[0].description == "get_file!"


@sync
@pytest.mark.rule("BR-P-04")
async def test_a_tool_off_the_allowlist_cannot_be_called() -> None:
    session = FakeSession(["get_file", "create_finding"])
    box = await build(session, ["get_file"])
    with pytest.raises(KeyError):
        await box.call("create_finding", {})
    assert session.sent == []


@sync
async def test_hidden_values_are_injected_and_model_supplied_ones_are_discarded() -> None:
    session = FakeSession(["get_file"])
    box = await build(session, ["get_file"])
    out = await box.call(
        "get_file", {"path": "A.java", "snapshot_id": "someone-else", "agent_run_id": "x"}
    )
    assert (out.text, out.is_error) == ("ok", False)
    assert session.sent == [("get_file", {"path": "A.java", **HIDDEN})]


@sync
async def test_an_allowlisted_tool_missing_from_every_server_fails_closed() -> None:
    with pytest.raises(ToolboxError, match="not found"):
        await build(FakeSession(["get_file"]), ["get_file", "grep_code"])


@sync
async def test_a_tool_name_served_twice_is_refused() -> None:
    with pytest.raises(ToolboxError, match="more than one"):
        await McpToolbox.build(
            {"a": FakeSession(["get_file"]), "b": FakeSession(["get_file"])},
            allowlist=["get_file"],
            hidden_values=HIDDEN,
        )


@sync
async def test_the_reserved_name_and_bad_hidden_values_are_refused() -> None:
    with pytest.raises(ToolboxError, match="reserved"):
        await build(FakeSession(["finish"]), ["finish"])
    with pytest.raises(ToolboxError, match="exactly"):
        await McpToolbox.build({}, allowlist=[], hidden_values={"snapshot_id": "s"})


@sync
async def test_a_server_error_result_is_passed_on_as_an_error() -> None:
    reply = CallToolResult(
        content=[TextContent(type="text", text="E_NOT_FOUND: nope")], isError=True
    )
    out = await (await build(FakeSession(["get_file"], reply=reply), ["get_file"])).call(
        "get_file", {}
    )
    assert (out.text, out.is_error) == ("E_NOT_FOUND: nope", True)


@sync
async def test_a_crash_or_a_timeout_becomes_a_fixed_unavailable_result() -> None:
    boom = await build(
        FakeSession(["get_file"], reply=RuntimeError("secret detail /etc/x")), ["get_file"]
    )
    out = await boom.call("get_file", {})
    assert (out.text, out.is_error) == (UNAVAILABLE, True) and "secret" not in out.text
    slow = await build(FakeSession(["get_file"], delay=1.0), ["get_file"], timeout_seconds=0.05)
    assert (await slow.call("get_file", {})).text == UNAVAILABLE


ECHO = Path(__file__).parent / "echo_server.py"


@sync
async def test_over_stdio_with_the_official_client() -> None:
    params = StdioServerParameters(command=sys.executable, args=[str(ECHO)])
    async with open_toolbox({"echo": params}, allowlist=["echo"], hidden_values=HIDDEN) as box:
        assert list(box.specs()[0].parameters["properties"]) == ["text"]
        out = await box.call("echo", {"text": "hi", "snapshot_id": "forged"})
    assert out.text == "hi|snap-1|run-1"


@sync
async def test_an_error_raised_inside_the_block_reaches_the_caller_unwrapped() -> None:
    class ProviderDown(Exception):
        pass

    params = StdioServerParameters(command=sys.executable, args=[str(ECHO)])
    with pytest.raises(ProviderDown):  # not an ExceptionGroup from the stdio task group
        async with open_toolbox({"echo": params}, allowlist=["echo"], hidden_values=HIDDEN):
            raise ProviderDown
