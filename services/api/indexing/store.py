"""Write a snapshot's chunks to PostgreSQL (build-plan 2.2). SQLAlchemy constructs only."""

from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.models.runs import MaskingEvent
from services.api.models.snapshot import Chunk

INSERT_BATCH = 500


async def replace_chunks(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    snapshot_id: str,
    chunks: Sequence[Chunk],
) -> None:
    """Replace the whole index of one snapshot in the caller's transaction.

    Chunks are derived data, so re-indexing replaces them; a chunk is never shared across
    snapshots (spec section 12). The caller commits, so a failure leaves the old index intact.
    """
    await conn.execute(delete(t.chunk).where(t.chunk.c.snapshot_id == snapshot_id))
    for i in range(0, len(chunks), INSERT_BATCH):
        await conn.execute(
            insert(t.chunk),
            [
                {
                    "chunk_id": c.chunk_id,
                    "snapshot_id": snapshot_id,
                    "project_id": project_id,
                    "file_path": c.file_path,
                    "kind": c.kind,
                    "symbol": c.symbol,
                    "start_line": c.start_line,
                    "end_line": c.end_line,
                    "content_hash": c.content_hash,
                    "text": c.text,
                    "embedding": c.embedding,
                }
                for c in chunks[i : i + INSERT_BATCH]
            ],
        )


async def record_masking(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    snapshot_id: str,
    events: Sequence[MaskingEvent],
    now: datetime,
    new_id: Callable[[], UUID] = uuid4,
) -> None:
    """Record masking counts by type for an index build, never a value (BR-SEC-01)."""
    if not events:
        return
    await conn.execute(
        insert(t.masking_event),
        [
            {
                "masking_event_id": new_id(),
                "project_id": project_id,
                "snapshot_id": snapshot_id,
                "type": e.type,
                "count": e.count,
                "created_at": now,
            }
            for e in events
        ],
    )
