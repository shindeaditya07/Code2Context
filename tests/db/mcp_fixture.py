"""A committed, seeded snapshot for MCP tool tests.

The tools commit their own transactions (coverage log rows), so the usual rolled-back transaction
does not isolate them. `seeded` inserts committed rows with a fresh project and removes them,
and the log rows that cascade from them, afterwards.
"""

import asyncio
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from services.api.db import schema as t
from services.api.indexing import LLMEmbedder, build_chunks
from services.api.indexing.store import replace_chunks
from services.api.ingest import ingest_snapshot
from services.api.llm.fake import FakeLLMClient
from services.mcp.code_index import CodeIndexContext
from tests.ingest.conftest import write

PLANTED = "AKIA" + "IOSFODNN7EXAMPLE"  # AWS's documented example key, split for the secret scanner
NOW = datetime(2026, 12, 18, tzinfo=UTC)

JAVA = f"""package demo.orders;

/** Cancels orders. */
public class OrderService {{
    // legacy key: {PLANTED}
    private int limit = 50;

    /** Cancel an order unless shipped. */
    public void cancel(Order order) {{
        if (order.isShipped()) {{
            throw new IllegalStateException("shipped");
        }}
    }}

    public void ship(Order order) {{
        order.setShipped(true);
    }}
}}
"""

SQL = (
    "CREATE TABLE orders (\n  id INT PRIMARY KEY,\n  status VARCHAR(10),\n  customer_id INT\n);\n"
    "CREATE TABLE customer (\n  customer_id INT PRIMARY KEY,\n  email VARCHAR(80) NOT NULL\n);\n"
    "CREATE TABLE order_line (\n  line_id INT PRIMARY KEY,\n"
    "  order_id INT NOT NULL REFERENCES orders (id),\n  sku VARCHAR(20)\n);\n"
    "CREATE VIEW open_orders AS SELECT * FROM orders WHERE status <> 'x';\n"
    "CREATE INDEX orders_status_ix ON orders (status);\n"
    "INSERT INTO orders VALUES (1, 'row-data-marker', 7);\n"
)
BIG = "\n".join(f"line{i}=value{i}" for i in range(1, 451)) + "\n"


@dataclass(frozen=True)
class Seeded:
    ctx: CodeIndexContext
    snapshot_id: str
    agent_run_id: str
    project_id: uuid.UUID
    root: Path
    engine: AsyncEngine


def _embedder_for(project_id: uuid.UUID, agent_run_id: uuid.UUID) -> LLMEmbedder:
    return LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)


@pytest.fixture
def seeded(migrated: None, tmp_path: Path) -> Iterator[Seeded]:
    url = os.environ["TEST_DATABASE_URL"]
    project = uuid.uuid4()
    src = tmp_path / "proj"
    write(src, "src/main/java/demo/OrderService.java", JAVA)
    write(src, "db/schema.sql", SQL)
    write(src, "config/big.properties", BIG)
    write(src, "lib/util.jar", b"PK\x03\x04\x00binary")
    store = tmp_path / "store"
    result = ingest_snapshot(
        kind="local_path",
        path=src,
        project_id=project,
        store_root=store,
        clock=lambda: NOW,
    )
    snap = result.snapshot.snapshot_id
    run_id, agent_run = uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(url, poolclass=NullPool)  # loop-safe across asyncio.run calls

    async def seed() -> None:
        built = await build_chunks(
            Path(result.snapshot.read_only_path), snap, result.files, _embedder_for(project, run_id)
        )
        async with engine.begin() as conn:
            await conn.execute(
                insert(t.snapshot).values(
                    **{**result.snapshot.model_dump(), "created_at": result.snapshot.created_at}
                )
            )
            await conn.execute(
                insert(t.file),
                [{**f.model_dump(), "project_id": project} for f in result.files],
            )
            await replace_chunks(conn, project_id=project, snapshot_id=snap, chunks=built.chunks)
            await conn.execute(
                insert(t.run).values(
                    run_id=run_id,
                    project_id=project,
                    snapshot_id=snap,
                    status="running",
                    budget={},
                    rules_version="0.1",
                    created_at=NOW,
                )
            )
            await conn.execute(
                insert(t.agent_run).values(
                    agent_run_id=agent_run,
                    run_id=run_id,
                    project_id=project,
                    agent="business_rules",
                    agent_version="0.0.1",
                    prompt_hash="sha256:" + "0" * 64,
                    model="fake",
                    status="running",
                    cost_inr=0,
                )
            )

    async def cleanup() -> None:
        async with engine.begin() as conn:
            await conn.execute(delete(t.snapshot).where(t.snapshot.c.snapshot_id == snap))

    asyncio.run(seed())
    try:
        ctx = CodeIndexContext(engine, store, _embedder_for, now=lambda: NOW)
        yield Seeded(ctx, snap, str(agent_run), project, store, engine)
    finally:
        asyncio.run(cleanup())
