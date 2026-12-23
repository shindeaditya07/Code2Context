"""`findings-store` MCP server (build-plan 3.3, docs/mcp-tool-contracts.md section 4, FR-7, FR-8).

Tools: `create_finding`, `list_findings`, `get_finding`. This is the only way an agent writes a
finding (invariant 2). There is deliberately no review tool and no tool that changes a status or
deletes (BR-P-04, BR-HR-02, BR-HR-04): review is a plain module in the API (3.4). A test asserts the
tool list.

`create_finding` runs V1 to V11, verifies evidence against the snapshot and then assigns the ID by
match-then-mint, all inside one transaction, so a rejected finding leaves nothing behind. Every
failure is a coded tool error whose text starts with the code (`E_RULE_VIOLATION:<check>`,
`E_CHECK_UNAVAILABLE`, `E_INVALID_INPUT`, `E_LIMIT`). Results are masked last by the shared runtime.

The registered tools' docstrings are prompt text shown to the model: changing one increments the
agent version (BR-CC-01).
"""

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from services.api.db import schema as t
from services.api.findings import evidence, ids, store, validators
from services.api.findings.errors import CheckUnavailable, InvalidFindingInput, RuleViolation
from services.api.indexing.ddl import SchemaModel
from services.api.ingest.errors import UnsafeInputError
from services.api.ingest.paths import resolve_inside
from services.api.models.findings import Agent, Confidence, Kind
from services.api.models.snapshot import Encoding
from services.api.settings import Settings

from .common import DEFAULT_LIMIT, CodedToolError, bounded_limit, limit_exceeded, not_found
from .runtime import Scope, respond, run_tool
from .schema import load_schema

MAX_EVIDENCE_REFS = 20  # fail closed (E_LIMIT) rather than read an unbounded number of files
STATUSES = ("Candidate", "Under Review", "Verified", "Rejected", "Needs Evidence")


@dataclass(frozen=True)
class FindingsContext:
    engine: AsyncEngine
    store_root: Path
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    new_id: Callable[[], UUID] = uuid4


def invalid_input(detail: str) -> CodedToolError:
    return CodedToolError("E_INVALID_INPUT", detail)


def _coded(error: Exception) -> CodedToolError:
    """Map a validator error to the tool error the contract names."""
    if isinstance(error, RuleViolation):
        return CodedToolError(error.code, error.violation.detail)
    if isinstance(error, CheckUnavailable):
        return CodedToolError(error.code, str(error))
    return invalid_input(str(error))


def _read_text(root: Path, rel: str, encoding: Encoding) -> str:
    return evidence.decode_source(resolve_inside(root, rel).read_bytes(), encoding)


async def _fetch_texts(
    conn: AsyncConnection, scope: Scope, paths: list[str]
) -> dict[str, str | Exception | None]:
    """Text of each cited file, read before the (synchronous) validators run.

    None means the snapshot has no such analysed file. A file that exists but cannot be read is
    kept as the error, so the validator's reader raises and V7 fails closed instead of reporting
    the file missing.
    """
    texts: dict[str, str | Exception | None] = {}
    for path in paths:
        if evidence.is_unsafe_path(path):
            texts[path] = None  # V7 reports it before it would read anything
            continue
        row = (
            await conn.execute(
                select(t.file.c.encoding, t.file.c.excluded_reason).where(
                    t.file.c.snapshot_id == scope.snapshot_id, t.file.c.path == path
                )
            )
        ).first()
        if row is None or row.excluded_reason is not None or row.encoding is None:
            texts[path] = None
            continue
        try:
            texts[path] = await asyncio.to_thread(_read_text, scope.root, path, row.encoding)
        except (OSError, UnicodeDecodeError, UnsafeInputError):
            texts[path] = RuntimeError("a cited file could not be read")
    return texts


async def _snapshot_access(
    conn: AsyncConnection, scope: Scope, draft: validators.FindingDraft
) -> validators.SnapshotAccess:
    texts = await _fetch_texts(conn, scope, list(store.evidence_files(draft)))

    def read(path: str) -> str | None:
        value = texts.get(path)
        if isinstance(value, Exception):
            raise value
        return value

    model: SchemaModel | Exception | None = None
    if validators.claims_declared(draft):  # only then does V11 need the DDL
        try:
            model, _ = await load_schema(conn, scope)
        except Exception as error:  # fail closed: V11 reports the extraction as unavailable
            model = error

    def schema() -> SchemaModel:
        if isinstance(model, SchemaModel):
            return model
        raise model or RuntimeError("schema was not loaded")

    return validators.SnapshotAccess(read, schema)


async def _check_run(conn: AsyncConnection, scope: Scope, draft: validators.FindingDraft) -> None:
    """The finding must come from the agent that owns this run, and the run must be running."""
    run = (
        await conn.execute(
            select(t.agent_run.c.agent, t.agent_run.c.agent_version, t.agent_run.c.status).where(
                t.agent_run.c.agent_run_id == scope.agent_run_id
            )
        )
    ).one()
    if run.status != "running":
        raise invalid_input("the agent run is not running")
    if (draft.agent, draft.agent_version) != (run.agent, run.agent_version):
        raise invalid_input("agent and agent_version must match the agent run")


async def create_finding(
    ctx: FindingsContext, snapshot_id: str, agent_run_id: str, finding: dict[str, Any]
) -> dict[str, Any]:
    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        try:
            draft = validators.validate_submission(finding)
            if len(draft.evidence) > MAX_EVIDENCE_REFS:
                raise limit_exceeded(f"at most {MAX_EVIDENCE_REFS} evidence references per finding")
            await _check_run(conn, scope, draft)
            snapshot = await _snapshot_access(conn, scope, draft)
            validators.verify_against_snapshot(draft, snapshot)
        except (RuleViolation, CheckUnavailable, InvalidFindingInput) as error:
            raise _coded(error) from None
        # Everything below runs only for a finding that passed V1 to V11 (invariant 5).
        await store.lock_ids(conn, scope.snapshot_id, draft.agent)
        stored = await store.load_stored(conn, scope.snapshot_id, draft.agent)
        taken = await store.taken_ids(conn, scope.agent_run_id)
        assigned = ids.assign_id(draft.agent, draft.claim, draft.evidence, stored, taken)
        if assigned.matched:
            await store.record_match(
                conn,
                project_id=scope.project_id,
                snapshot_id=scope.snapshot_id,
                agent_run_id=scope.agent_run_id,
                agent=draft.agent,
                finding_id=assigned.id,
                now=ctx.now,
            )
            decisions = await store.latest_decisions(conn, scope.snapshot_id)
            status = store.derive_status(decisions.get(assigned.id))
        else:
            await store.insert_finding(
                conn,
                project_id=scope.project_id,
                snapshot_id=scope.snapshot_id,
                agent_run_id=scope.agent_run_id,
                finding_id=assigned.id,
                draft=draft,
                now=ctx.now,
                new_id=ctx.new_id,
            )
            status = "Candidate"
        return {"id": assigned.id, "status": status, "matched_existing": assigned.matched}, []

    return await run_tool(ctx, "create_finding", snapshot_id, agent_run_id, body)


def _one_of(value: str | None, allowed: tuple[str, ...], name: str) -> None:
    if value is not None and value not in allowed:
        raise invalid_input(f"{name} must be one of: {', '.join(allowed)}")


async def list_findings(
    ctx: FindingsContext,
    snapshot_id: str,
    agent_run_id: str,
    agent: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    min_confidence: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    bounded_limit(limit)
    _one_of(agent, get_args(Agent), "agent")
    _one_of(kind, get_args(Kind), "kind")
    _one_of(status, STATUSES, "status")
    _one_of(min_confidence, get_args(Confidence), "min_confidence")

    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        summaries, truncated = await store.list_summaries(
            conn,
            scope.snapshot_id,
            agent=agent,
            kind=kind,
            status=status,
            min_confidence=min_confidence,
            limit=limit,
        )
        return {"findings": [asdict(s) for s in summaries], "truncated": truncated}, []

    return await run_tool(ctx, "list_findings", snapshot_id, agent_run_id, body)


async def get_finding(
    ctx: FindingsContext, snapshot_id: str, agent_run_id: str, id: str
) -> dict[str, Any]:
    async def body(
        conn: AsyncConnection, scope: Scope
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        found = await store.get_one(conn, scope.snapshot_id, id)
        if found is None:
            raise not_found(f"finding {id}")
        return found, []

    return await run_tool(ctx, "get_finding", snapshot_id, agent_run_id, body)


def create_server(ctx: FindingsContext) -> FastMCP:
    """Register the three tools. The docstrings below are the tool descriptions the model sees."""
    server = FastMCP("findings-store")

    @server.tool(name="create_finding")
    async def create_finding_tool(
        snapshot_id: str, agent_run_id: str, finding: dict[str, Any]
    ) -> CallToolResult:
        """Record one finding. finding has: agent, agent_version, kind (code_fact, business_intent
        or inference), claim (one statement), confidence (Certain, Likely, Guessing or Unknown),
        gap, missing_input, evidence (list of file, start_line, end_line, content_hash; take the
        hash from get_file or get_table), flags (empty list) and payload for your agent. Do not
        send id, status or snapshot_id: the id is assigned and a new finding is always Candidate.
        Certain is for facts a reader can verify in the cited lines and never for business intent
        or inference. Without evidence use Unknown with missing_input. On a failed check the error
        is E_RULE_VIOLATION:V<n> with one line saying what to change; correct it and retry. Returns
        id, status and matched_existing (true when the finding already existed and nothing was
        written)."""
        return await respond(create_finding(ctx, snapshot_id, agent_run_id, finding))

    @server.tool(name="list_findings")
    async def list_findings_tool(
        snapshot_id: str,
        agent_run_id: str,
        agent: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        min_confidence: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> CallToolResult:
        """List finding summaries (id, agent, kind, claim, confidence, status, evidence_count),
        optionally filtered by agent, kind, status or min_confidence (Unknown, Guessing, Likely,
        Certain). Default limit 50, maximum 200; truncated is true when more exist."""
        return await respond(
            list_findings(
                ctx, snapshot_id, agent_run_id, agent, kind, status, min_confidence, limit
            )
        )

    @server.tool(name="get_finding")
    async def get_finding_tool(snapshot_id: str, agent_run_id: str, id: str) -> CallToolResult:
        """Get one finding by id with its evidence and its current verification status."""
        return await respond(get_finding(ctx, snapshot_id, agent_run_id, id))

    return server


def build_context(settings: Settings | None = None) -> FindingsContext:
    """Production wiring from the typed Settings. No model or embedding call, so no egress."""
    settings = settings or Settings()
    engine = create_async_engine(
        settings.database_url, pool_pre_ping=True, pool_recycle=1800, pool_timeout=10
    )
    return FindingsContext(engine, settings.snapshot_store_path)


def main() -> None:
    """Run over stdio as a child process of the API (spec section 14)."""
    create_server(build_context()).run(transport="stdio")


if __name__ == "__main__":
    main()
