"""The agent's view of MCP tools (build-plan 3.5, docs/mcp-tool-contracts.md section 1).

A `Toolbox` offers the model only the tools on the agent's allowlist, with `snapshot_id` and
`agent_run_id` removed from their schemas, and injects those two values on every call. Values the
model supplies for them are discarded, so a model cannot point a tool at another snapshot or run.
The allowlist is checked again at call time: a name that was never offered is refused, not sent.

`McpToolbox` talks to the real servers through MCP client sessions. Every call has a timeout, and an
unexpected failure becomes a fixed `E_UNAVAILABLE` result, never a stack trace (AGENTS.md sections
3 and 4.1).
"""

import asyncio
import copy
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent

from services.api.llm.types import ToolSpec

HIDDEN_ARGUMENTS = ("snapshot_id", "agent_run_id")
RESERVED_TOOL = "finish"  # owned by the runtime, never a server tool
DEFAULT_TOOL_TIMEOUT_SECONDS = 60.0
UNAVAILABLE = "E_UNAVAILABLE: the tool call failed"


class ToolboxError(Exception):
    """The toolbox cannot be built safely (clashing names, a missing allowlisted tool)."""


@dataclass(frozen=True)
class ToolOutput:
    text: str
    is_error: bool


class Toolbox(Protocol):
    def specs(self) -> list[ToolSpec]:
        """The tools the model may call, hidden arguments already removed."""
        ...

    async def call(self, name: str, arguments: Mapping[str, Any]) -> ToolOutput:
        """Call an offered tool. A name that was not offered raises KeyError."""
        ...


class ToolSession(Protocol):
    """The part of an MCP ClientSession the toolbox uses."""

    async def list_tools(self) -> Any: ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> CallToolResult: ...


def strip_hidden(
    schema: Mapping[str, Any], hidden: Sequence[str] = HIDDEN_ARGUMENTS
) -> dict[str, Any]:
    """Copy of a tool's input schema without the hidden arguments."""
    clean = copy.deepcopy(dict(schema))
    properties = clean.get("properties")
    if isinstance(properties, dict):
        for key in hidden:
            properties.pop(key, None)
    required = clean.get("required")
    if isinstance(required, list):
        clean["required"] = [key for key in required if key not in hidden]
        if not clean["required"]:
            del clean["required"]
    return clean


def _text_of(result: CallToolResult) -> str:
    return "\n".join(part.text for part in result.content if isinstance(part, TextContent))


class McpToolbox:
    def __init__(
        self,
        offered: Mapping[str, tuple[ToolSession, ToolSpec, frozenset[str]]],
        hidden_values: Mapping[str, str],
        timeout_seconds: float,
    ) -> None:
        self._offered = dict(offered)
        self._hidden = dict(hidden_values)
        self._timeout = timeout_seconds

    @classmethod
    async def build(
        cls,
        sessions: Mapping[str, ToolSession],
        *,
        allowlist: Sequence[str],
        hidden_values: Mapping[str, str],
        timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
    ) -> "McpToolbox":
        """List each server's tools and keep exactly the allowlisted ones (fail closed)."""
        if RESERVED_TOOL in allowlist:
            raise ToolboxError(f"{RESERVED_TOOL!r} is reserved for the runtime")
        if set(hidden_values) != set(HIDDEN_ARGUMENTS):
            raise ToolboxError("hidden values must be exactly snapshot_id and agent_run_id")
        wanted = set(allowlist)
        offered: dict[str, tuple[ToolSession, ToolSpec, frozenset[str]]] = {}
        for session in sessions.values():
            for tool in (await session.list_tools()).tools:
                if tool.name not in wanted:
                    continue
                if tool.name in offered:
                    raise ToolboxError(f"tool {tool.name!r} is served by more than one server")
                properties = tool.inputSchema.get("properties", {})
                spec = ToolSpec(
                    name=tool.name,
                    description=tool.description or "",
                    parameters=strip_hidden(tool.inputSchema),
                )
                offered[tool.name] = (session, spec, frozenset(properties) & set(HIDDEN_ARGUMENTS))
        missing = wanted - set(offered)
        if missing:
            raise ToolboxError(f"allowlisted tools not found on any server: {sorted(missing)}")
        return cls(offered, hidden_values, timeout_seconds)

    def specs(self) -> list[ToolSpec]:
        return [spec for _, spec, _ in self._offered.values()]

    async def call(self, name: str, arguments: Mapping[str, Any]) -> ToolOutput:
        session, _, hidden_keys = self._offered[name]  # KeyError: never offered
        injected = {k: v for k, v in arguments.items() if k not in HIDDEN_ARGUMENTS}
        injected.update({k: self._hidden[k] for k in hidden_keys})
        try:
            async with asyncio.timeout(self._timeout):
                result = await session.call_tool(name, injected)
        except Exception:  # fail closed with a fixed message; no detail leaks
            return ToolOutput(UNAVAILABLE, True)
        return ToolOutput(_text_of(result), bool(result.isError))


@asynccontextmanager
async def open_toolbox(
    servers: Mapping[str, StdioServerParameters],
    *,
    allowlist: Sequence[str],
    hidden_values: Mapping[str, str],
    timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
) -> AsyncIterator[McpToolbox]:
    """Start the servers as stdio child processes and close them when the agent run ends."""
    try:
        async with AsyncExitStack() as stack:
            sessions: dict[str, ToolSession] = {}
            for server_name, params in servers.items():
                read, write = await stack.enter_async_context(stdio_client(params))
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                sessions[server_name] = session
            yield await McpToolbox.build(
                sessions,
                allowlist=allowlist,
                hidden_values=hidden_values,
                timeout_seconds=timeout_seconds,
            )
    except BaseExceptionGroup as group:
        # The stdio client runs in an anyio task group, which wraps whatever the caller raised
        # inside the block. Hand callers the error they raised (a provider error must reach the
        # code that handles provider errors), unless several different errors occurred.
        leaves = _leaves(group)
        if len(leaves) == 1:
            raise leaves[0] from None
        raise


def _leaves(group: BaseExceptionGroup[BaseException]) -> list[BaseException]:
    found: list[BaseException] = []
    for error in group.exceptions:
        if isinstance(error, BaseExceptionGroup):
            found.extend(_leaves(error))
        else:
            found.append(error)
    return found
