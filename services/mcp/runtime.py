"""Shared runtime of the MCP servers: scope resolution, coverage logging and error mapping.

Every tool of every server runs through `run_tool`, so the order is the same everywhere: resolve
the snapshot and agent run, run the body, mask and cap the result (BR-SEC-01), then log coverage.
Unexpected errors fail closed with a fixed message (AGENTS.md section 3).
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from mcp.types import CallToolResult, TextContent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from services.api.db import schema as t
from services.api.ingest.store import snapshot_dir

from .common import CodedToolError, finish, log_tool_call, not_found, parse_uuid


class ToolContext(Protocol):
    """What the runtime needs from a server's context (read-only attributes)."""

    @property
    def engine(self) -> AsyncEngine: ...

    @property
    def store_root(self) -> Path: ...

    @property
    def now(self) -> Callable[[], datetime]: ...

    @property
    def new_id(self) -> Callable[[], UUID]: ...


@dataclass(frozen=True)
class Scope:
    project_id: UUID
    agent_run_id: UUID
    snapshot_id: str
    root: Path


async def resolve_scope(
    conn: AsyncConnection, ctx: ToolContext, snapshot_id: str, agent_run_id: str
) -> Scope:
    run_id = parse_uuid(agent_run_id, "agent_run_id")
    snap = (
        await conn.execute(
            select(t.snapshot.c.project_id).where(t.snapshot.c.snapshot_id == snapshot_id)
        )
    ).first()
    if snap is None:
        raise not_found(f"snapshot {snapshot_id}")
    run = (
        await conn.execute(
            select(t.agent_run.c.agent_run_id).where(t.agent_run.c.agent_run_id == run_id)
        )
    ).first()
    if run is None:
        raise not_found("agent run")
    root = snapshot_dir(ctx.store_root, snapshot_id) / "tree"  # layout: store.py
    return Scope(snap.project_id, run_id, snapshot_id, root)


async def run_tool(
    ctx: ToolContext,
    tool: str,
    snapshot_id: str,
    agent_run_id: str,
    body: Callable[
        [AsyncConnection, Scope], Awaitable[tuple[dict[str, Any], list[dict[str, Any]]]]
    ],
) -> dict[str, Any]:
    """Run one tool: resolve scope, run the body, log coverage, mask and cap the result.

    A failing tool is logged with its error code, in its own transaction so the log survives the
    rollback of the tool's work.
    """
    scope: Scope | None = None
    try:
        async with ctx.engine.begin() as conn:
            scope = await resolve_scope(conn, ctx, snapshot_id, agent_run_id)
            result, ranges = await body(conn, scope)
            result = {"snapshot_id": snapshot_id, **result}
            finished = finish(result)  # masks and enforces the size cap before anything is logged
            await log_tool_call(
                conn,
                project_id=scope.project_id,
                agent_run_id=scope.agent_run_id,
                snapshot_id=snapshot_id,
                tool=tool,
                ranges=ranges,
                error_code=None,
                now=ctx.now,
                new_id=ctx.new_id,
            )
            return finished
    except CodedToolError as exc:
        await log_failure(ctx, scope, tool, snapshot_id, exc.code)
        raise
    except Exception:
        # Fail closed with a fixed message: an unexpected error text could carry a path, a query or
        # source text out to the model (AGENTS.md section 3).
        await log_failure(ctx, scope, tool, snapshot_id, "E_UNAVAILABLE")
        raise CodedToolError(
            "E_UNAVAILABLE", "the tool could not complete; retry or continue without it"
        ) from None


async def log_failure(
    ctx: ToolContext, scope: "Scope | None", tool: str, snapshot_id: str, code: str
) -> None:
    if scope is None:  # unknown snapshot or run: there is nothing valid to attach the row to
        return
    async with ctx.engine.begin() as conn:
        await log_tool_call(
            conn,
            project_id=scope.project_id,
            agent_run_id=scope.agent_run_id,
            snapshot_id=snapshot_id,
            tool=tool,
            ranges=[],
            error_code=code,
            now=ctx.now,
            new_id=ctx.new_id,
        )


async def respond(call: Awaitable[dict[str, Any]]) -> CallToolResult:
    """Return coded errors as the tool result itself, so the text begins with the code
    (mcp-tool-contracts.md section 1); FastMCP would otherwise prefix its own wording."""
    try:
        result = await call
    except CodedToolError as exc:
        return CallToolResult(content=[TextContent(type="text", text=str(exc))], isError=True)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
        structuredContent=result,
    )
