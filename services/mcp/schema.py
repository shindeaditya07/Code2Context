"""`schema` MCP server (build-plan 2.5, docs/mcp-tool-contracts.md section 3, FR-4, spec 7.7).

Read-only. Tools: `list_tables`, `get_table`, `list_relationships`, `list_objects`. They answer from
the deterministic DDL extractor (`services/api/indexing/ddl.py`), the same one validator check V11
uses, so what a tool calls "declared" is what V11 will accept. The server reads SQL files from the
snapshot only; it never returns row data (business rules 7.7), and data files are excluded at
ingest. Results go through the shared runtime: scope, coverage log, masking last, size cap.

The registered tools' docstrings are prompt text shown to the model: changing one increments the
agent version (BR-CC-01).
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from services.api.db import schema as t
from services.api.findings import evidence
from services.api.indexing import ddl
from services.api.ingest.errors import UnsafeInputError
from services.api.ingest.paths import resolve_inside
from services.api.models.snapshot import Encoding
from services.api.settings import Settings

from .common import DEFAULT_LIMIT, bounded_limit, invalid_range, limit_exceeded, not_found
from .runtime import Scope, respond, run_tool

OBJECT_KINDS = ("view", "procedure", "trigger", "index", "sequence")
MAX_SQL_FILES = 500  # fail closed (E_LIMIT) rather than read an unbounded number of files


@dataclass(frozen=True)
class SchemaContext:
    engine: AsyncEngine
    store_root: Path
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    new_id: Callable[[], UUID] = uuid4


def _read(root: Path, rel: str, encoding: Encoding) -> str:
    return evidence.decode_source(resolve_inside(root, rel).read_bytes(), encoding)


async def load_schema(
    conn: AsyncConnection, scope: Scope
) -> tuple[ddl.SchemaModel, dict[str, str]]:
    """Extract the schema from the snapshot's non-excluded SQL files; also return their text."""
    rows = (
        await conn.execute(
            select(t.file.c.path, t.file.c.encoding)
            .where(
                t.file.c.snapshot_id == scope.snapshot_id,
                t.file.c.language == "sql",
                t.file.c.excluded_reason.is_(None),
            )
            .order_by(t.file.c.path)
            .limit(MAX_SQL_FILES + 1)
        )
    ).all()
    if len(rows) > MAX_SQL_FILES:
        raise limit_exceeded(f"more than {MAX_SQL_FILES} SQL files in the snapshot")
    texts: dict[str, str] = {}
    for row in rows:
        if row.encoding is None:
            continue
        try:
            texts[row.path] = await asyncio.to_thread(_read, scope.root, row.path, row.encoding)
        except (OSError, UnicodeDecodeError, UnsafeInputError):
            # A file we cannot read must not look like "no tables in it": the whole call fails.
            raise RuntimeError("unreadable sql file") from None
    return ddl.extract_schema(texts.items()), texts


def _warnings(model: ddl.SchemaModel) -> dict[str, Any]:
    return {
        "unreadable_statements": [
            {"source_file": u.source_file, "start_line": u.start_line} for u in model.unreadable
        ]
    }


def _range(file: str, start: int, end: int) -> dict[str, Any]:
    return {"file": file, "start_line": start, "end_line": end}


async def list_tables(
    ctx: SchemaContext,
    snapshot_id: str,
    agent_run_id: str,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    bounded_limit(limit)

    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        model, _ = await load_schema(conn, scope)
        shown = model.tables[:limit]
        result = {
            "tables": [
                {
                    "name": tb.name,
                    "column_count": len(tb.columns),
                    "source_file": tb.source_file,
                    "start_line": tb.start_line,
                }
                for tb in shown
            ],
            "truncated": len(model.tables) > limit,
            **_warnings(model),
        }
        return result, [_range(tb.source_file, tb.start_line, tb.end_line) for tb in shown]

    return await run_tool(ctx, "list_tables", snapshot_id, agent_run_id, body)


def _column_json(column: ddl.Column) -> dict[str, Any]:
    return {
        "name": column.name,
        "type": column.type,
        "nullable": column.nullable,
        "primary_key": column.primary_key,
    }


async def get_table(
    ctx: SchemaContext, snapshot_id: str, agent_run_id: str, name: str
) -> dict[str, Any]:
    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        model, texts = await load_schema(conn, scope)
        found = model.definitions(name)
        if not found:
            raise not_found(f"table {name}")
        table = found[0]
        result: dict[str, Any] = {
            "name": table.name,
            "columns": [_column_json(c) for c in table.columns],
            "declared_foreign_keys": [
                {
                    "name": fk.name,
                    "columns": list(fk.columns),
                    "ref_table": fk.ref_table,
                    "ref_columns": list(fk.ref_columns),
                    "source_file": fk.source_file,
                    "start_line": fk.start_line,
                    "end_line": fk.end_line,
                }
                for fk in table.foreign_keys
            ],
            "source_file": table.source_file,
            "start_line": table.start_line,
            "end_line": table.end_line,
            # Hash of the exact range, so it can be cited as evidence (BR-QA-04).
            "content_hash": evidence.hash_range(
                texts[table.source_file], table.start_line, table.end_line
            ),
            # A table defined again elsewhere is reported, never silently merged.
            "also_defined_in": [
                {"source_file": d.source_file, "start_line": d.start_line} for d in found[1:]
            ],
            **_warnings(model),
        }
        return result, [_range(d.source_file, d.start_line, d.end_line) for d in found]

    return await run_tool(ctx, "get_table", snapshot_id, agent_run_id, body)


async def list_relationships(
    ctx: SchemaContext, snapshot_id: str, agent_run_id: str, include_implied: bool = True
) -> dict[str, Any]:
    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        model, _ = await load_schema(conn, scope)
        rels = ddl.relationships(model, include_implied)
        result = {
            "relationships": [
                {
                    "from_table": r.from_table,
                    "from_columns": list(r.from_columns),
                    "to_table": r.to_table,
                    "to_columns": list(r.to_columns),
                    "declared": r.declared,
                    "basis": r.basis,
                    "source_file": r.source_file,
                    "start_line": r.start_line,
                    "end_line": r.end_line,
                }
                for r in rels
            ],
            **_warnings(model),
        }
        ranges = [
            _range(r.source_file, r.start_line, r.end_line)
            for r in rels
            if r.source_file is not None and r.start_line is not None and r.end_line is not None
        ]
        return result, ranges

    return await run_tool(ctx, "list_relationships", snapshot_id, agent_run_id, body)


async def list_objects(
    ctx: SchemaContext, snapshot_id: str, agent_run_id: str, kind: str, limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    bounded_limit(limit)
    if kind not in OBJECT_KINDS:  # a coded error, not a schema-validation message
        raise invalid_range(f"kind must be one of {', '.join(OBJECT_KINDS)}")

    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        model, _ = await load_schema(conn, scope)
        matching = [o for o in model.objects if o.kind == kind]
        shown = matching[:limit]
        result = {
            "kind": kind,
            "objects": [
                {"name": o.name, "source_file": o.source_file, "start_line": o.start_line}
                for o in shown
            ],
            "truncated": len(matching) > limit,
            **_warnings(model),
        }
        return result, [_range(o.source_file, o.start_line, o.end_line) for o in shown]

    return await run_tool(ctx, "list_objects", snapshot_id, agent_run_id, body)


def create_server(ctx: SchemaContext) -> FastMCP:
    """Register the four tools. The docstrings below are the tool descriptions the model sees."""
    server = FastMCP("schema")

    @server.tool(name="list_tables")
    async def list_tables_tool(
        snapshot_id: str, agent_run_id: str, limit: int = DEFAULT_LIMIT
    ) -> CallToolResult:
        """List the tables defined in the snapshot's SQL files: name, column count and where each
        is defined. Default limit 50, maximum 200; truncated is true when more exist. Lists
        statements the parser could not read under unreadable_statements."""
        return await respond(list_tables(ctx, snapshot_id, agent_run_id, limit))

    @server.tool(name="get_table")
    async def get_table_tool(snapshot_id: str, agent_run_id: str, name: str) -> CallToolResult:
        """Get one table: columns with type, nullability and primary key, declared foreign keys,
        and the file and line range with a content hash that can be cited as evidence. The name
        is case-insensitive. A table defined in more than one file is listed in also_defined_in."""
        return await respond(get_table(ctx, snapshot_id, agent_run_id, name))

    @server.tool(name="list_relationships")
    async def list_relationships_tool(
        snapshot_id: str, agent_run_id: str, include_implied: bool = True
    ) -> CallToolResult:
        """List relationships between tables. declared is true only for foreign keys written in
        the DDL. An implied relationship is a guess from naming, with its basis stated; confirm it
        in code before reporting it as more than Guessing."""
        return await respond(list_relationships(ctx, snapshot_id, agent_run_id, include_implied))

    @server.tool(name="list_objects")
    async def list_objects_tool(
        snapshot_id: str, agent_run_id: str, kind: str, limit: int = DEFAULT_LIMIT
    ) -> CallToolResult:
        """List database objects of one kind: view, procedure, trigger, index or sequence (functions
        are listed as procedure). Returns name and location. Default limit 50, maximum 200."""
        return await respond(list_objects(ctx, snapshot_id, agent_run_id, kind, limit))

    return server


def build_context(settings: Settings | None = None) -> SchemaContext:
    """Production wiring from the typed Settings. No model or embedding call, so no egress."""
    settings = settings or Settings()
    engine = create_async_engine(
        settings.database_url, pool_pre_ping=True, pool_recycle=1800, pool_timeout=10
    )
    return SchemaContext(engine, settings.snapshot_store_path)


def main() -> None:
    """Run over stdio as a child process of the API (spec section 14)."""
    create_server(build_context()).run(transport="stdio")


if __name__ == "__main__":
    main()
