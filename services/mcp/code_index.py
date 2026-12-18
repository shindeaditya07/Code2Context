"""`code-index` MCP server (build-plan 2.4, docs/mcp-tool-contracts.md section 2, FR-4).

Read-only: nothing here writes to a snapshot or to the indexed data; the only writes are append-only
`tool_call_log` rows (coverage) and the `model_call` row for a query embedding. Every tool takes
`snapshot_id` and `agent_run_id`; the orchestrator's wrapper hides them from the model and injects
them (contract section 1). Every result is masked last (BR-SEC-01), and every error is coded.

The tool functions are plain async functions over a `CodeIndexContext`, so they are unit-testable;
`create_server` registers them with FastMCP. The docstrings of the registered tools are prompt text
shown to the model: changing one increments the agent version (BR-CC-01).
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

import regex
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from services.api.db import schema as t
from services.api.findings import evidence
from services.api.indexing import Embedder, LLMEmbedder, hybrid_search
from services.api.ingest.errors import UnsafeInputError
from services.api.ingest.paths import resolve_inside
from services.api.ingest.store import snapshot_dir
from services.api.llm.db_recorder import DbCallRecorder
from services.api.llm.factory import build_llm_client, check_egress
from services.api.llm.resilience import CircuitBreaker
from services.api.models.snapshot import Encoding
from services.api.settings import Settings

from .common import (
    DEFAULT_LIMIT,
    CodedToolError,
    bounded_limit,
    finish,
    invalid_range,
    limit_exceeded,
    log_tool_call,
    not_found,
    parse_uuid,
)

MAX_FILE_LINES = 400  # get_file, contract section 2
MAX_SEARCH_K = 20
MAX_PATTERN_CHARS = 200
MAX_GREP_LINE_CHARS = 2000  # longer lines are searched only up to this length
GREP_TIMEOUT_S = 0.25  # per regex call; a pathological pattern fails with E_LIMIT, never hangs
SYMBOL_KINDS = ("class", "method", "function")

EmbedderFactory = Callable[[UUID, UUID], Embedder]


@dataclass(frozen=True)
class CodeIndexContext:
    """Everything a tool needs. `embedder_for(project_id, agent_run_id)` returns an embedder whose
    calls are recorded against that run (BR-OR-04)."""

    engine: AsyncEngine
    store_root: Path
    embedder_for: EmbedderFactory
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    new_id: Callable[[], UUID] = uuid4


@dataclass(frozen=True)
class _Scope:
    project_id: UUID
    agent_run_id: UUID
    snapshot_id: str
    root: Path


async def _scope(
    conn: AsyncConnection, ctx: CodeIndexContext, snapshot_id: str, agent_run_id: str
) -> _Scope:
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
    return _Scope(snap.project_id, run_id, snapshot_id, root)


async def _run_tool(
    ctx: CodeIndexContext,
    tool: str,
    snapshot_id: str,
    agent_run_id: str,
    body: Callable[
        [AsyncConnection, _Scope], Awaitable[tuple[dict[str, Any], list[dict[str, Any]]]]
    ],
) -> dict[str, Any]:
    """Run one tool: resolve scope, run the body, log coverage, mask and cap the result.

    A failing tool is logged with its error code, in its own transaction so the log survives the
    rollback of the tool's work.
    """
    scope: _Scope | None = None
    try:
        async with ctx.engine.begin() as conn:
            scope = await _scope(conn, ctx, snapshot_id, agent_run_id)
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
        await _log_failure(ctx, scope, tool, snapshot_id, exc.code)
        raise
    except Exception:
        # Fail closed with a fixed message: an unexpected error text could carry a path, a query or
        # source text out to the model (AGENTS.md section 3).
        await _log_failure(ctx, scope, tool, snapshot_id, "E_UNAVAILABLE")
        raise CodedToolError(
            "E_UNAVAILABLE", "the tool could not complete; retry or continue without it"
        ) from None


async def _log_failure(
    ctx: CodeIndexContext, scope: "_Scope | None", tool: str, snapshot_id: str, code: str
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


# --- list_files -------------------------------------------------------------------------------


async def list_files(
    ctx: CodeIndexContext,
    snapshot_id: str,
    agent_run_id: str,
    path_prefix: str | None = None,
    language: str | None = None,
    include_excluded: bool = False,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    bounded_limit(limit)

    async def body(
        conn: AsyncConnection, scope: _Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        query = select(
            t.file.c.path, t.file.c.language, t.file.c.line_count, t.file.c.excluded_reason
        ).where(t.file.c.snapshot_id == scope.snapshot_id)
        if not include_excluded:  # BR-IN-03: excluded files only on request
            query = query.where(t.file.c.excluded_reason.is_(None))
        if path_prefix:
            query = query.where(t.file.c.path.startswith(path_prefix, autoescape=True))
        if language:
            query = query.where(t.file.c.language == language)
        rows = (await conn.execute(query.order_by(t.file.c.path).limit(limit + 1))).all()
        files = [
            {
                "path": r.path,
                "language": r.language,
                "line_count": r.line_count,
                "excluded_reason": r.excluded_reason,
            }
            for r in rows[:limit]
        ]
        return {"files": files, "truncated": len(rows) > limit}, []  # lists no source lines

    return await _run_tool(ctx, "list_files", snapshot_id, agent_run_id, body)


# --- search_code ------------------------------------------------------------------------------


async def search_code(
    ctx: CodeIndexContext,
    snapshot_id: str,
    agent_run_id: str,
    query: str,
    k: int = 8,
    path_prefix: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    if not 1 <= k <= MAX_SEARCH_K:
        raise limit_exceeded(f"k must be between 1 and {MAX_SEARCH_K}")
    if not query.strip():
        raise invalid_range("query is empty")

    async def body(
        conn: AsyncConnection, scope: _Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        embedder = ctx.embedder_for(scope.project_id, scope.agent_run_id)
        hits = await hybrid_search(
            conn,
            embedder,
            scope.snapshot_id,
            query,
            limit=k,
            path_prefix=path_prefix,
            language=language,
        )
        hashes = {
            r.chunk_id: r.content_hash
            for r in (
                await conn.execute(
                    select(t.chunk.c.chunk_id, t.chunk.c.content_hash).where(
                        t.chunk.c.snapshot_id == scope.snapshot_id,
                        t.chunk.c.chunk_id.in_([h.chunk_id for h in hits]),
                    )
                )
            )
        }
        results = [
            {
                "chunk_id": str(h.chunk_id),
                "path": h.file_path,
                "symbol": h.symbol,
                "start_line": h.start_line,
                "end_line": h.end_line,
                "score": round(h.score, 6),
                "text": h.text,
                "content_hash": hashes[h.chunk_id],
            }
            for h in hits
        ]
        ranges = [
            {"file": h.file_path, "start_line": h.start_line, "end_line": h.end_line} for h in hits
        ]
        return {"results": results}, ranges

    return await _run_tool(ctx, "search_code", snapshot_id, agent_run_id, body)


# --- get_file ---------------------------------------------------------------------------------


def _read_text(root: Path, rel: str, encoding: Encoding) -> str:
    return evidence.decode_source(resolve_inside(root, rel).read_bytes(), encoding)


async def get_file(
    ctx: CodeIndexContext,
    snapshot_id: str,
    agent_run_id: str,
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
) -> dict[str, Any]:
    async def body(
        conn: AsyncConnection, scope: _Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        row = (
            await conn.execute(
                select(t.file.c.path, t.file.c.encoding, t.file.c.excluded_reason).where(
                    t.file.c.snapshot_id == scope.snapshot_id, t.file.c.path == path
                )
            )
        ).first()
        if row is None:
            raise not_found(f"file {path}")
        if row.excluded_reason is not None or row.encoding is None:
            raise not_found(f"file {path} is excluded ({row.excluded_reason})")
        try:
            text = await asyncio.to_thread(_read_text, scope.root, row.path, row.encoding)
        except (OSError, UnicodeDecodeError, UnsafeInputError):
            raise not_found(f"file {path} cannot be read from the snapshot") from None
        lines = evidence.split_lines(text)
        total = len(lines)
        start = 1 if start_line is None else start_line
        end = total if end_line is None else end_line
        if start < 1 or start > end or end > total:
            raise invalid_range(f"lines {start}-{end} outside 1-{total}")
        if end - start + 1 > MAX_FILE_LINES:
            raise limit_exceeded(
                f"at most {MAX_FILE_LINES} lines per call; request a smaller range"
            )
        # content_hash is of the unmasked range, so it can be cited as evidence even where masking
        # replaced a secret in the returned text.
        result = {
            "path": row.path,
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "text": "\n".join(lines[start - 1 : end]),
            "content_hash": evidence.hash_range(text, start, end),
        }
        return result, [{"file": row.path, "start_line": start, "end_line": end}]

    return await _run_tool(ctx, "get_file", snapshot_id, agent_run_id, body)


# --- get_symbol -------------------------------------------------------------------------------

_SIGNATURE_SKIP = re.compile(r"^\s*(/\*|\*|//|@|$)")


def _signature(text: str) -> tuple[str, int]:
    """First declaration line of a chunk (skipping comments and annotations) and its 0-based
    offset. A chunk made only of comments falls back to its first line."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not _SIGNATURE_SKIP.match(line):
            return line.strip(), i
    return lines[0].strip(), 0


async def get_symbol(
    ctx: CodeIndexContext,
    snapshot_id: str,
    agent_run_id: str,
    name: str,
    kind: Literal["class", "method", "function"] | None = None,
) -> dict[str, Any]:
    if not name.strip():
        raise invalid_range("name is empty")

    async def body(
        conn: AsyncConnection, scope: _Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        symbol = t.chunk.c.symbol
        query = select(
            t.chunk.c.file_path,
            t.chunk.c.kind,
            symbol,
            t.chunk.c.start_line,
            t.chunk.c.end_line,
            t.chunk.c.text,
        ).where(
            t.chunk.c.snapshot_id == scope.snapshot_id,
            t.chunk.c.kind.in_(SYMBOL_KINDS if kind is None else (kind,)),
            (symbol == name) | symbol.endswith("." + name, autoescape=True),
        )
        rows = (
            await conn.execute(
                query.order_by(t.chunk.c.file_path, t.chunk.c.start_line).limit(DEFAULT_LIMIT)
            )
        ).all()
        matches: list[dict[str, Any]] = []
        ranges: list[dict[str, Any]] = []
        for r in rows:
            signature, offset = _signature(r.text)
            matches.append(
                {
                    "path": r.file_path,
                    "kind": r.kind,
                    "symbol": r.symbol,
                    "signature": signature,
                    "start_line": r.start_line,
                    "end_line": r.end_line,
                }
            )
            line = r.start_line + offset
            ranges.append({"file": r.file_path, "start_line": line, "end_line": line})
        return {"matches": matches}, ranges

    return await _run_tool(ctx, "get_symbol", snapshot_id, agent_run_id, body)


# --- grep_code --------------------------------------------------------------------------------


def _grep_file(
    root: Path, rel: str, encoding: Encoding, pattern: "regex.Pattern[str]", room: int
) -> list[tuple[int, str]]:
    """Matching (line, text) pairs of one file, at most `room`. Raises TimeoutError."""
    lines = evidence.split_lines(_read_text(root, rel, encoding))
    found: list[tuple[int, str]] = []
    for number, line in enumerate(lines, start=1):
        if pattern.search(line[:MAX_GREP_LINE_CHARS], timeout=GREP_TIMEOUT_S):
            found.append((number, line))
            if len(found) >= room:
                break
    return found


async def grep_code(
    ctx: CodeIndexContext,
    snapshot_id: str,
    agent_run_id: str,
    pattern: str,
    path_prefix: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    bounded_limit(limit)
    if not pattern:
        raise invalid_range("pattern is empty")
    if len(pattern) > MAX_PATTERN_CHARS:
        raise limit_exceeded(f"pattern longer than {MAX_PATTERN_CHARS} characters")
    mode = "regex"
    try:
        compiled = regex.compile(pattern)
    except regex.error:
        # Not a valid regex (an unbalanced "(" in a URL or SQL string, say): match it as text.
        compiled = regex.compile(regex.escape(pattern))
        mode = "literal"

    async def body(
        conn: AsyncConnection, scope: _Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        query = select(t.file.c.path, t.file.c.encoding).where(
            t.file.c.snapshot_id == scope.snapshot_id,
            t.file.c.excluded_reason.is_(None),
            t.file.c.encoding.is_not(None),
        )
        if path_prefix:
            query = query.where(t.file.c.path.startswith(path_prefix, autoescape=True))
        files = (await conn.execute(query.order_by(t.file.c.path))).all()
        matches: list[dict[str, Any]] = []
        for f in files:
            room = limit + 1 - len(matches)
            try:
                found = await asyncio.to_thread(
                    _grep_file, scope.root, f.path, f.encoding, compiled, room
                )
            except TimeoutError:
                raise limit_exceeded("pattern is too slow to evaluate; simplify it") from None
            except (OSError, UnicodeDecodeError, UnsafeInputError):
                raise not_found(f"file {f.path} cannot be read from the snapshot") from None
            matches.extend({"path": f.path, "line": n, "text": text} for n, text in found)
            if len(matches) > limit:
                break
        truncated = len(matches) > limit
        matches = matches[:limit]
        ranges = [
            {"file": m["path"], "start_line": m["line"], "end_line": m["line"]} for m in matches
        ]
        return {"matches": matches, "truncated": truncated, "mode": mode}, ranges

    return await _run_tool(ctx, "grep_code", snapshot_id, agent_run_id, body)


# --- server -----------------------------------------------------------------------------------


async def _respond(call: Awaitable[dict[str, Any]]) -> CallToolResult:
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


def create_server(ctx: CodeIndexContext) -> FastMCP:
    """Register the five tools. The docstrings below are the tool descriptions the model sees."""
    server = FastMCP("code-index")

    @server.tool(name="list_files")
    async def list_files_tool(
        snapshot_id: str,
        agent_run_id: str,
        path_prefix: str | None = None,
        language: str | None = None,
        include_excluded: bool = False,
        limit: int = DEFAULT_LIMIT,
    ) -> CallToolResult:
        """List files of the snapshot: path, language, line count and, for excluded files, the
        reason. Excluded files (binary, generated, minified, vendored) appear only when
        include_excluded is true. Default limit 50, maximum 200; truncated is true when more
        exist."""
        return await _respond(
            list_files(
                ctx, snapshot_id, agent_run_id, path_prefix, language, include_excluded, limit
            )
        )

    @server.tool(name="search_code")
    async def search_code_tool(
        snapshot_id: str,
        agent_run_id: str,
        query: str,
        k: int = 8,
        path_prefix: str | None = None,
        language: str | None = None,
    ) -> CallToolResult:
        """Hybrid keyword and embedding search over the snapshot's code chunks. Returns up to k
        (maximum 20) results with path, symbol, line range, score, the chunk text and its content
        hash. Use grep_code instead for an exact string such as a URL, queue name or config key."""
        return await _respond(
            search_code(ctx, snapshot_id, agent_run_id, query, k, path_prefix, language)
        )

    @server.tool(name="get_file")
    async def get_file_tool(
        snapshot_id: str,
        agent_run_id: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> CallToolResult:
        """Read lines of one file (1-based, inclusive). At most 400 lines per call; larger ranges
        fail with E_LIMIT. Returns the text and the content hash of exactly the returned range,
        which can be cited directly as evidence."""
        return await _respond(get_file(ctx, snapshot_id, agent_run_id, path, start_line, end_line))

    @server.tool(name="get_symbol")
    async def get_symbol_tool(
        snapshot_id: str,
        agent_run_id: str,
        name: str,
        kind: Literal["class", "method", "function"] | None = None,
    ) -> CallToolResult:
        """Find classes, methods and functions by name (a bare name such as cancel also matches
        OrderService.cancel). Returns path, kind, signature and line range for each match."""
        return await _respond(get_symbol(ctx, snapshot_id, agent_run_id, name, kind))

    @server.tool(name="grep_code")
    async def grep_code_tool(
        snapshot_id: str,
        agent_run_id: str,
        pattern: str,
        path_prefix: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> CallToolResult:
        """Exact or regular-expression match over the non-excluded files, one line at a time.
        Returns path, line number and line text. A pattern that is not a valid regular expression is
        matched as plain text (mode literal). Pattern limit 200 characters."""
        return await _respond(
            grep_code(ctx, snapshot_id, agent_run_id, pattern, path_prefix, limit)
        )

    return server


def build_context(settings: Settings | None = None) -> CodeIndexContext:
    """Production wiring from the typed Settings (the only place environment is read)."""
    settings = settings or Settings()
    check_egress(settings)  # BR-SEC-03
    engine = create_async_engine(
        settings.database_url, pool_pre_ping=True, pool_recycle=1800, pool_timeout=10
    )
    recorder = DbCallRecorder(engine)
    breaker = CircuitBreaker()

    def embedder_for(project_id: UUID, agent_run_id: UUID) -> Embedder:
        client = build_llm_client(
            settings,
            recorder=recorder,
            project_id=project_id,
            agent_run_id=agent_run_id,
            breaker=breaker,
        )
        return LLMEmbedder(client, model=settings.embed_model, dimensions=settings.embed_dimensions)

    return CodeIndexContext(engine, settings.snapshot_store_path, embedder_for)


def main() -> None:
    """Run over stdio as a child process of the API (spec section 14)."""
    create_server(build_context()).run(transport="stdio")


if __name__ == "__main__":
    main()
