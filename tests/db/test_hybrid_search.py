"""Hybrid search against a real PostgreSQL with pgvector (build-plan 2.3)."""

import uuid
from collections.abc import Sequence

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.indexing import LLMEmbedder, hybrid_search
from services.api.indexing.store import replace_chunks
from services.api.llm.fake import FakeLLMClient
from services.api.models.snapshot import Chunk

from .conftest import in_tx
from .test_chunk_index import add_file
from .test_constraints import PROJECT, SNAP, H, make_snapshot

OTHER = "snap_fedcba9876543210"
EMB = LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)


async def put(
    conn: AsyncConnection, snap: str, rows: Sequence[tuple[str, str | None, str, str]]
) -> None:
    """rows: (file, symbol, text, text to embed). The fake embedder is hash-based, so the text that
    is embedded is chosen separately to make a chunk nearest to a given query."""
    chunks = []
    for i, (path, symbol, body, embed_as) in enumerate(rows, start=1):
        vec = (await EMB.embed([embed_as]))[0]
        chunks.append(
            Chunk(
                chunk_id=uuid.uuid4(),
                snapshot_id=snap,
                file_path=path,
                kind="method",
                symbol=symbol,
                start_line=i,
                end_line=i,
                content_hash=H,
                text=body,
                embedding=vec,
            )
        )
    await replace_chunks(conn, project_id=PROJECT, snapshot_id=snap, chunks=chunks)


def test_keyword_match_finds_a_camel_case_symbol(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(
            conn,
            SNAP,
            [
                ("A.java", "OrderService.cancel", "reject shipped orders", "unrelated one"),
                ("A.java", "OrderService.fee", "free shipping threshold", "unrelated two"),
            ],
        )
        hits = await hybrid_search(conn, EMB, SNAP, "where is cancel handled?")
        assert hits[0].symbol == "OrderService.cancel"
        assert hits[0].matched_by in {"keyword", "both"}

    in_tx(body)


def test_vector_match_finds_a_chunk_with_no_shared_words(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(
            conn,
            SNAP,
            [
                ("A.java", "A.one", "alpha", "alpha"),
                ("A.java", "A.two", "beta", "the exact query text"),
                ("A.java", "A.three", "gamma", "gamma"),
            ],
        )
        hits = await hybrid_search(conn, EMB, SNAP, "the exact query text", limit=3)
        assert hits[0].symbol == "A.two"
        assert hits[0].matched_by in {"vector", "both"}
        assert len(hits) == 3  # the exact scan always fills the candidate list

    in_tx(body)


def test_a_chunk_found_by_both_rankers_beats_one_found_by_one(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(
            conn,
            SNAP,
            [
                ("A.java", "A.kw", "shipping fee rule", "far away 1"),
                ("A.java", "A.both", "shipping fee rule", "shipping fee rule"),
                ("A.java", "A.vec", "nothing", "far away 2"),
            ],
        )
        hits = await hybrid_search(conn, EMB, SNAP, "shipping fee rule", limit=3)
        assert hits[0].symbol == "A.both" and hits[0].matched_by == "both"
        assert hits[0].score > hits[1].score

    in_tx(body)


def test_never_returns_another_snapshots_chunks(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap=OTHER, checksum="c2")
        await add_file(conn, "A.java")
        await add_file(conn, "A.java", snap=OTHER)
        await put(conn, SNAP, [("A.java", "Mine.cancel", "cancel mine", "cancel mine")])
        await put(conn, OTHER, [("A.java", "Theirs.cancel", "cancel theirs", "cancel theirs")])
        hits = await hybrid_search(conn, EMB, SNAP, "cancel")
        assert [h.symbol for h in hits] == ["Mine.cancel"]
        assert await hybrid_search(conn, EMB, "snap_00000000000000aa", "cancel") == []

    in_tx(body)


def test_limit_and_bad_limit(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(conn, SNAP, [("A.java", f"A.m{i}", "common words", f"v{i}") for i in range(6)])
        assert len(await hybrid_search(conn, EMB, SNAP, "common words", limit=2)) == 2
        with pytest.raises(ValueError):
            await hybrid_search(conn, EMB, SNAP, "x", limit=0)
        with pytest.raises(ValueError):
            await hybrid_search(conn, EMB, SNAP, "x", limit=101)

    in_tx(body)


def test_query_of_only_stop_words_still_returns_vector_results(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(conn, SNAP, [("A.java", "A.m", "text", "what is the")])
        hits = await hybrid_search(conn, EMB, SNAP, "what is the")
        assert [h.matched_by for h in hits] == ["vector"]

    in_tx(body)


@pytest.mark.rule("BR-SEC-01")
def test_secret_in_the_query_is_masked_before_embedding(migrated: None) -> None:
    key = "AKIA" + "IOSFODNN7EXAMPLE"
    fake = FakeLLMClient(embed_dimensions=768)
    emb = LLMEmbedder(fake, model="fake", dimensions=768)

    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "A.java")
        await put(conn, SNAP, [("A.java", "A.m", "text", "x")])
        await hybrid_search(conn, emb, SNAP, f"where is {key} used")

    in_tx(body)
    assert all(key not in text for batch in fake.embed_requests for text in batch)


def test_a_crowded_neighbouring_snapshot_does_not_starve_the_filtered_search(
    migrated: None,
) -> None:
    # ADR 0004 risk: a global ANN index with a snapshot filter can return too few rows when another
    # snapshot holds the nearest neighbours. The exact scan must still fill the list.
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await make_snapshot(conn, snap=OTHER, checksum="c2")
        await add_file(conn, "A.java")
        await add_file(conn, "A.java", snap=OTHER)
        await put(
            conn, SNAP, [("A.java", f"Mine.m{i}", f"mine {i}", f"mine {i}") for i in range(3)]
        )
        crowd = [("A.java", f"Theirs.m{i}", "crowd", "the query") for i in range(150)]
        await put(conn, OTHER, crowd)
        hits = await hybrid_search(conn, EMB, SNAP, "the query", limit=3)
        assert len(hits) == 3
        assert all(h.symbol and h.symbol.startswith("Mine.") for h in hits)

    in_tx(body)


def test_path_prefix_and_language_narrow_before_ranking(migrated: None) -> None:
    async def body(conn: AsyncConnection) -> None:
        await make_snapshot(conn)
        await add_file(conn, "src/A.java")
        await add_file(conn, "db/s.sql")
        await conn.execute(
            update(t.file).where(t.file.c.path == "src/A.java").values(language="java")
        )
        await conn.execute(update(t.file).where(t.file.c.path == "db/s.sql").values(language="sql"))
        await put(
            conn,
            SNAP,
            [
                ("src/A.java", "A.order", "order table", "order table"),
                ("db/s.sql", "orders", "order table", "order table"),
            ],
        )
        everything = await hybrid_search(conn, EMB, SNAP, "order table")
        assert {h.file_path for h in everything} == {"src/A.java", "db/s.sql"}
        only_db = await hybrid_search(conn, EMB, SNAP, "order table", path_prefix="db/")
        assert [h.file_path for h in only_db] == ["db/s.sql"]
        only_java = await hybrid_search(conn, EMB, SNAP, "order table", language="java")
        assert [h.file_path for h in only_java] == ["src/A.java"]
        # a LIKE wildcard in the prefix is a literal, not a pattern
        assert await hybrid_search(conn, EMB, SNAP, "order table", path_prefix="%") == []

    in_tx(body)
