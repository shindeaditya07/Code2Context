"""Shared behaviour of every MCP server (docs/mcp-tool-contracts.md section 1).

Coded errors, bounds, masking as the final step, and the size cap on a tool result. Pure functions
except `log_tool_call`.
"""

import json
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.masking import mask_text

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_RESULT_CHARS = (
    200_000  # AGENTS.md section 3: an oversized tool result is refused, not truncated
)

# Structural values that are never prose: masking them would corrupt an id or a hash (a sha256 is
# high entropy and would be flagged as a secret).
_UNMASKED_KEYS = frozenset(
    {"snapshot_id", "chunk_id", "content_hash", "kind", "language", "excluded_reason", "mode"}
)


class CodedToolError(ToolError):
    """A tool error whose message starts with a code from the contract (section 1)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def not_found(detail: str) -> CodedToolError:
    return CodedToolError("E_NOT_FOUND", detail)


def invalid_range(detail: str) -> CodedToolError:
    return CodedToolError("E_INVALID_RANGE", detail)


def limit_exceeded(detail: str) -> CodedToolError:
    return CodedToolError("E_LIMIT", detail)


def bounded_limit(limit: int) -> int:
    if not 1 <= limit <= MAX_LIMIT:
        raise limit_exceeded(f"limit must be between 1 and {MAX_LIMIT}")
    return limit


def parse_uuid(value: str, what: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise not_found(f"{what} is not a valid id") from None


def mask_result(value: Any, key: str | None = None) -> Any:
    """Mask every text field of a result, recursively (BR-SEC-01). Always the last step."""
    if isinstance(value, str):
        return value if key in _UNMASKED_KEYS else mask_text(value).text
    if isinstance(value, Mapping):
        return {k: mask_result(v, k) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_result(v, key) for v in value]
    return value


def finish(result: dict[str, Any]) -> dict[str, Any]:
    """Mask, then enforce the size cap on what will actually be sent."""
    masked: dict[str, Any] = mask_result(result)
    if len(json.dumps(masked, default=str)) > MAX_RESULT_CHARS:
        raise limit_exceeded("result too large; narrow the query or request fewer items")
    return masked


async def log_tool_call(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    agent_run_id: UUID,
    snapshot_id: str,
    tool: str,
    ranges: list[dict[str, Any]],
    error_code: str | None,
    now: Callable[[], datetime],
    new_id: Callable[[], UUID] = uuid4,
) -> None:
    """One tool_call_log row: file paths and line ranges only, never source text (coverage)."""
    await conn.execute(
        insert(t.tool_call_log).values(
            tool_call_id=new_id(),
            project_id=project_id,
            agent_run_id=agent_run_id,
            snapshot_id=snapshot_id,
            tool=tool,
            ranges=ranges,
            error_code=error_code,
            created_at=now(),
        )
    )
