"""Chunk storage and search indexes (build-plan 2.2): replacement, full-text, vector, cascade."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.indexing.store import record_masking, replace_chunks
from services.api.llm.fake import _vector
from services.api.models.runs import MaskingEvent
from services.api.models.snapshot import Chunk

from .conftest import in_tx
from .test_constraints import PROJECT, SNAP, H, make_snapshot


def chunk(path: str, symbol: str | None, body: str, snap: str = SNAP, n: int = 1) -> Chunk:
    return Chunk(
        chunk_id=uuid.uuid4(),
        snapshot_id=snap,
        file_path=path,
        kind="method",
        symbol=symbol,
        start_line=n,
        end_line=n,
        content_hash=H,
        text=body,
        embedding=list(_vector(body, 768)),
    )


async def add_file(conn: AsyncConnection, path: str, snap: str = SNAP) -> None:
    await conn.execute(
        insert(t.file).values(
            snapshot_id=snap,
            project_id=PROJECT,
            path=path,
            line_count=1,
            content_hash=H,
            encoding="utf-8",
        )
    )


def test_replace_chunks_replaces_only_that_snapshot(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap="snap_fedcba9876543210", checksum="c2")
        await add_file(conn, "A.java")
        await add_file(conn, "A.java", snap="snap_fedcba9876543210")
        other = chunk("A.java", "A.other", "other", snap="snap_fedcba9876543210")
        await replace_chunks(
            conn, project_id=PROJECT, snapshot_id="snap_fedcba9876543210", chunks=[other]
        )
        await replace_chunks(
            conn, project_id=PROJECT, snapshot_id=SNAP, chunks=[chunk("A.java", "A.m", "old")]
        )
        await replace_chunks(
            conn, project_id=PROJECT, snapshot_id=SNAP, chunks=[chunk("A.java", "A.n", "new")]
        )
        rows = (await conn.execute(select(t.chunk.c.symbol, t.chunk.c.snapshot_id))).all()
        assert sorted(rows) == [("A.n", SNAP), ("A.other", "snap_fedcba9876543210")]

    in_tx(body)


def test_full_text_search_finds_symbol_and_text_scoped_to_a_snapshot(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await replace_chunks(
            conn,
            project_id=PROJECT,
            snapshot_id=SNAP,
            chunks=[
                chunk("A.java", "OrderService.cancel", "reject shipped orders", n=1),
                chunk("A.java", "OrderService.fee", "free shipping threshold", n=2),
            ],
        )
        query = func.plainto_tsquery("simple", "cancel")
        hit = await conn.execute(
            select(t.chunk.c.symbol).where(t.chunk.c.tsv.op("@@")(query))  # symbol is searchable
        )
        assert [r[0] for r in hit] == ["OrderService.cancel"]
        query = func.plainto_tsquery("simple", "service")  # camel case is split
        hit = await conn.execute(select(t.chunk.c.symbol).where(t.chunk.c.tsv.op("@@")(query)))
        assert len([r for r in hit]) == 2
        query = func.plainto_tsquery("simple", "threshold")
        hit = await conn.execute(select(t.chunk.c.symbol).where(t.chunk.c.tsv.op("@@")(query)))
        assert [r[0] for r in hit] == ["OrderService.fee"]  # text is searchable

    in_tx(body)


def test_vector_search_returns_the_nearest_chunk(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await replace_chunks(
            conn,
            project_id=PROJECT,
            snapshot_id=SNAP,
            chunks=[chunk("A.java", f"s{i}", f"body {i}", n=i + 1) for i in range(5)],
        )
        q = list(_vector("body 3", 768))
        nearest = await conn.execute(
            select(t.chunk.c.symbol)
            .where(t.chunk.c.snapshot_id == SNAP)
            .order_by(t.chunk.c.embedding.cosine_distance(q))
            .limit(1)
        )
        assert nearest.scalar_one() == "s3"

    in_tx(body)


def test_chunks_cascade_with_their_snapshot_and_masking_is_counts_only(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await replace_chunks(
            conn, project_id=PROJECT, snapshot_id=SNAP, chunks=[chunk("A.java", "A.m", "x")]
        )
        await record_masking(
            conn,
            project_id=PROJECT,
            snapshot_id=SNAP,
            events=[MaskingEvent(type="aws_access_key_id", count=2)],
            now=datetime(2026, 12, 18, tzinfo=UTC),
        )
        assert (
            await conn.execute(select(func.count()).select_from(t.masking_event))
        ).scalar_one() == 1
        await conn.execute(delete(t.snapshot).where(t.snapshot.c.snapshot_id == SNAP))
        assert (await conn.execute(select(func.count()).select_from(t.chunk))).scalar_one() == 0

    in_tx(body)


def test_hnsw_and_gin_indexes_exist(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        rows = await conn.execute(
            text("select indexname, indexdef from pg_indexes where tablename = 'chunk'")
        )
        defs = {r[0]: r[1] for r in rows}
        assert "USING hnsw" in defs["ix_chunk_embedding"]
        assert "vector_cosine_ops" in defs["ix_chunk_embedding"]
        assert "USING gin" in defs["ix_chunk_tsv"]
        assert "ix_chunk_snapshot_id" in defs

    in_tx(body)
