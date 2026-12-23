"""Agent coverage from the tool call log (spec section 10, FR-9, BR-IN-04).

Coverage is the share of lines in an agent's scope that any tool returned to it. It says what the
agent *saw*, not what it understood, and the statement says so. It is computed from `tool_call_log`
(file paths and line ranges only, never source text), never from what the model claims.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t


@dataclass(frozen=True)
class Coverage:
    files_in_scope: int
    files_touched: int
    lines_in_scope: int
    lines_seen: int

    @property
    def pct(self) -> float | None:
        """None when the scope is empty: there is nothing to cover and no percentage to claim."""
        if self.lines_in_scope == 0:
            return None
        return round(100 * self.lines_seen / self.lines_in_scope, 2)


def compute_coverage(scope: Mapping[str, int], ranges: Iterable[Mapping[str, Any]]) -> Coverage:
    """scope maps file path to its line count; ranges are {file, start_line, end_line} (1-based,
    inclusive). Ranges outside the scope or the file are ignored or clipped."""
    spans: dict[str, list[tuple[int, int]]] = {}
    for item in ranges:
        path, start, end = item.get("file"), item.get("start_line"), item.get("end_line")
        if not isinstance(path, str) or path not in scope:
            continue
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        start, end = max(start, 1), min(end, scope[path])
        if start <= end:
            spans.setdefault(path, []).append((start, end))
    seen = sum(_union_length(s) for s in spans.values())
    return Coverage(len(scope), len(spans), sum(scope.values()), seen)


def _union_length(spans: Sequence[tuple[int, int]]) -> int:
    total, current_end = 0, 0
    for start, end in sorted(spans):
        start = max(start, current_end + 1)
        if end >= start:
            total += end - start + 1
            current_end = end
    return total


def coverage_statement(coverage: Coverage) -> str:
    """The sentence artifacts carry (BR-OUT-01). 'Seen' is not 'understood'."""
    if coverage.pct is None:
        return "No files were in this agent's scope, so no coverage can be stated."
    return (
        f"The agent's tools returned {coverage.lines_seen:,} of {coverage.lines_in_scope:,} lines "
        f"in its scope ({coverage.pct:.1f}%), touching {coverage.files_touched:,} of "
        f"{coverage.files_in_scope:,} files. This is what was seen, not what was understood."
    )


async def load_coverage(
    conn: AsyncConnection,
    snapshot_id: str,
    agent_run_id: UUID,
    languages: Sequence[str],
) -> Coverage:
    """Scope: analysed (not excluded) files of the given languages. Failed tool calls count for
    nothing: the log row of an error returned no lines."""
    files = await conn.execute(
        select(t.file.c.path, t.file.c.line_count).where(
            t.file.c.snapshot_id == snapshot_id,
            t.file.c.excluded_reason.is_(None),
            t.file.c.language.in_(list(languages)),
        )
    )
    scope = {row.path: row.line_count for row in files}
    logged = await conn.execute(
        select(t.tool_call_log.c.ranges).where(
            t.tool_call_log.c.agent_run_id == agent_run_id,
            t.tool_call_log.c.snapshot_id == snapshot_id,
            t.tool_call_log.c.error_code.is_(None),
        )
    )
    return compute_coverage(scope, (r for row in logged for r in row.ranges))
